#!/usr/bin/env python3
"""Import a private package exclusively from a complete, SHA-256-bound manifest."""
from __future__ import annotations

import builtins
import hashlib
import importlib.abc
import importlib.util
import os
import json
import keyword
import re
import signal
import stat
import sys
from pathlib import Path, PurePosixPath
from types import MappingProxyType


_SOURCE_LIMIT = 16 * 1024 * 1024


def _regular_bytes(descriptor: int, path: Path) -> bytes:
    with os.fdopen(descriptor, "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > _SOURCE_LIMIT:
            raise ImportError(f"Not a bounded single-link regular source: {path}")
        data = source.read(_SOURCE_LIMIT + 1)
        after = os.fstat(source.fileno())
        def signature(item):
            return (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if len(data) > _SOURCE_LIMIT or signature(before) != signature(after):
            raise ImportError(f"Source changed while reading: {path}")
        return data


def _read_source(path: Path) -> bytes:
    strict = all(hasattr(os, flag) for flag in ("O_CLOEXEC", "O_NOFOLLOW", "O_DIRECTORY")) and os.open in os.supports_dir_fd
    if not strict:
        chain = (path, *path.parents)
        before = [item.lstat() for item in chain]
        if any(stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400 for info in before):
            raise ImportError(f"Linked source path: {path}")
        data = _regular_bytes(os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)), path)
        after = [item.lstat() for item in chain]
        def identity(info):
            return (info.st_dev, info.st_ino, info.st_mode, getattr(info, "st_file_attributes", 0))
        if list(map(identity, before)) != list(map(identity, after)):
            raise ImportError(f"Source path changed while reading: {path}")
        return data
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    directory = os.open(path.anchor, flags | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        return _regular_bytes(os.open(path.name, flags | os.O_NONBLOCK, dir_fd=directory), path)
    finally:
        os.close(directory)


def bootstrap(manifest: dict[str, str], cli_path: Path, namespace: str):
    """Validate all sources, then lazily execute only their verified byte snapshots."""
    forbidden = set(sys.stdlib_module_names) | set(sys.builtin_module_names) | set(dir(builtins))
    identifier = re.compile(r"[A-Za-z_][A-Za-z_0-9]*\Z")
    if not isinstance(namespace, str) or not identifier.fullmatch(namespace) or namespace in forbidden or keyword.iskeyword(namespace):
        raise ImportError("Invalid or shadowing package namespace")
    if any(name == namespace or name.startswith(namespace + ".") for name in sys.modules):
        raise ImportError(f"Package namespace already exists: {namespace}")
    if not isinstance(manifest, dict) or not manifest:
        raise ImportError("An explicit nonempty source manifest is required")
    cli_path = Path(os.path.abspath(cli_path))
    try:
        source_root = cli_path.resolve(strict=True).parent
    except (OSError, RuntimeError) as exc:
        raise ImportError("Cannot resolve the runtime source directory") from exc
    modules, hashes, root = {}, {}, None
    for relative, digest in dict(manifest).items():
        if not isinstance(relative, str) or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ImportError("Invalid source manifest entry")
        path = PurePosixPath(relative)
        if path.is_absolute() or str(path) != relative or ".." in path.parts or len(path.parts) < 2 or path.suffix != ".py":
            raise ImportError(f"Invalid source path: {relative}")
        parts = (*path.parts[:-1], path.stem)
        package = parts[-1] == "__init__"
        names = parts[:-1] if package else parts
        if any(not identifier.fullmatch(name) or name in forbidden or keyword.iskeyword(name) or name.startswith("__") for name in names):
            raise ImportError(f"Invalid or shadowing module path: {relative}")
        if root is None:
            root = names[0]
        if names[0] != root:
            raise ImportError("All modules must belong to one package directory")
        name = ".".join((namespace, *names[1:]))
        if name in modules or name in {namespace + ".CLI_PATH", namespace + ".MODULE_NAMES", namespace + ".verify_sources"}:
            raise ImportError(f"Module name collision: {name}")
        modules[name] = (source_root / relative, package)
        hashes[name] = digest
    if namespace not in modules or not modules[namespace][1]:
        raise ImportError("Package __init__.py is missing")
    for name in modules:
        if name != namespace and (name.rpartition(".")[0] not in modules or not modules[name.rpartition(".")[0]][1]):
            raise ImportError(f"Parent package is missing: {name}")

    def verify_sources():
        checked = {}
        for name, (path, _) in modules.items():
            try:
                data = _read_source(path)
            except OSError as exc:
                raise ImportError(f"Cannot safely read source: {path}") from exc
            if hashlib.sha256(data).hexdigest() != hashes[name]:
                raise ImportError(f"Source digest mismatch: {path}")
            checked[name] = data
        return checked

    sources = verify_sources()  # Nothing is compiled or executed before this completes.

    class BoundModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
        def find_spec(self, fullname, path=None, target=None):
            if fullname != namespace and not fullname.startswith(namespace + "."):
                return None
            if fullname not in modules:
                raise ModuleNotFoundError(f"Unbound module: {fullname}", name=fullname)
            filename, package = modules[fullname]
            return importlib.util.spec_from_loader(fullname, self, origin=str(filename), is_package=package)

        def create_module(self, spec):
            return None

        def exec_module(self, module):
            path, package = modules[module.__name__]
            module.__file__, module.__cached__ = str(path), None
            if package:
                module.__path__ = []
            if module.__name__ == namespace:
                module.CLI_PATH = cli_path
                module.MODULE_NAMES = MappingProxyType({path.relative_to(source_root).as_posix(): name for name, (path, _) in modules.items()})
                module.verify_sources = verify_sources
            exec(compile(sources[module.__name__], str(path), "exec", dont_inherit=True), module.__dict__)

    finder = BoundModules()
    package = importlib.util.module_from_spec(finder.find_spec(namespace))
    if sys.modules.setdefault(namespace, package) is not package:
        raise ImportError(f"Package namespace already exists: {namespace}")
    sys.meta_path.insert(0, finder)
    try:
        finder.exec_module(package)
    except BaseException:
        sys.meta_path.remove(finder)
        for name in list(sys.modules):
            if name == namespace or name.startswith(namespace + "."):
                del sys.modules[name]
        raise
    return package


# BEGIN RUNTIME MANIFEST
RUNTIME_MANIFEST = {
    "forge/__init__.py": "f6b2a10e6ee7118cac49c823f53216f5952058d206db18bf681db53864afa73f",
    "forge/actions.py": "9e01b2dbae283e33f251bf2132ee2a4d8054d2b008f415e07a6a92e7f496530d",
    "forge/artifacts.py": "b6e56b3f23f85eaf263add6396d437eac5ac3d5d05c3fe05813dfb9daf3e27b6",
    "forge/authority.py": "dc3b592eeb2deba8e5778887f68c1435c4b04a7b215bc6b7f028c8a995563b41",
    "forge/build_measurements.py": "6ff2d3ac787003271ddfdc51e29d17836498d75947663bbd05ebd77299e76fa8",
    "forge/capabilities.py": "ebef1571dc7a3c2a2ea5a2559270e4fda63effc0aedfcd69e732332df1d1b10a",
    "forge/child_process.py": "257b32bf2dca70fd00f4ea76f43633163633aa5c2d258f784560e1cdadbe023e",
    "forge/cli.py": "74768e40b13d23fb29f1a859600ae5bfb0a7e0936437e202750b5305ece66d56",
    "forge/codex_config.py": "9df770ee4f828c1664aa9a66beb2ec8ea73da8923ba84257350acfd031414ae9",
    "forge/command_args.py": "46ec41dc6480f0a0ba5220cc4d73044c5f6ddd70d80b5b7af1c0016c9c7fa8d7",
    "forge/compatibility.py": "067e220d73d3a474ead9a60ed755b914ce82bc3dd0e1941ecc43087a79253576",
    "forge/context.py": "7faa1d85ba6ccbaefcf541a0e3db683025fc956dcfb31a5d37ddaabd949d6a12",
    "forge/context_links.py": "f25cb14325975797f4b187dbb3c6f3d54cb03e84e9700114c455d95103a11004",
    "forge/delivery.py": "836bc1fb6fd465b50435c7e9555aa27b2470ac9be6ef8d99d2cf5e9acda4b360",
    "forge/delivery_artifacts.py": "7195dcb682cb51143e90dfd630ee8d1ad9f6cb8866204b4b31b37b52532c5169",
    "forge/delivery_cli.py": "5a9d51afe273d52e414d37eac0b269a0c02f8474cc11da7544d5ba75a214c13a",
    "forge/delivery_group.py": "78b09f71ec06fc621089ef9ea6518f1d9562538a37cedef8352a8f977cba62f1",
    "forge/delivery_stages.py": "ba7e340ccd293b1fa8b265ab742b8bb32a7a1b7afae38d7faf12fde16fa6de95",
    "forge/delivery_summary.py": "387d882d551c27dd7773075f8687b4448189cc3497a95e8a42373cd58a057a3d",
    "forge/detached_authority.py": "64af8bc7521a0d4f21c1aca0099fb34aaed157b7a64400243e2f8ba6920a8536",
    "forge/detached_context.py": "0ecc75152bd3a1ab8004869eb0e442593ead9c0f6b9a10ea1656dca0482f8fc9",
    "forge/detached_contract.py": "a4339d74352e81977e9c306abd07b9aad0ae8bc39d8e091711341343b7d2f2e0",
    "forge/detached_progress.py": "5956d9bda2fc712556e57137e58e18973662651ffabe39a5ff31ce76c907f800",
    "forge/detached_record.py": "8a4d5725e8312a1e025152e1d35c20c08e1be09c97c326bd31752a9dce935632",
    "forge/detached_setup.py": "c843e034882ddccfddbbe2f5272a1868771ff7bc3c6f7fe2981965b8d477518f",
    "forge/detached_state.py": "e824795dd334ae395e2b34c4879fa2305913ab0ee3c56f76feb0a5ac3ccc39b6",
    "forge/diffs.py": "8ee0bd77fb807eeb418c40f30e8c61be10284546433d6c7504376b1f6d239c68",
    "forge/doctor.py": "f5b407386d8fb53209121cf57a3a8515583daac60a0adea5325f286c5c1c6a87",
    "forge/evaluations.py": "b97b11563e019cdd31f42d9a096691eada8187b5446113535bff4d1a508de0e3",
    "forge/evidence.py": "b162cdd6f77960163dd7b2fc43fa572ccbd723f9777097c60cfdcd7d689c13ae",
    "forge/flights.py": "8727e27ea649a37a55bb783e58ba9e96b717816f8103601cf1ebc01b978202b2",
    "forge/gates.py": "5fbd9a87344e780bde5b8c990038c0ccec3e8dbb39286e94525878a9b294f3aa",
    "forge/group_evidence.py": "47f3d70460767799b99b3f22982d82a30440647cb1eaef95dca2b8a0660b540a",
    "forge/handoff.py": "f4f7e4ce6d71305c0e2e15023152687ed598454a6638c634bb5637810bd9f7bc",
    "forge/handoff_host.py": "e47298e46bdaeb336e6537436cf3c77ce63ce98ab797e3ff1a26749d1a7d023f",
    "forge/handoff_wire.py": "43477d8cc74aa8c015e6f5780ee3daade133182291ce84a99acf0725952bbed0",
    "forge/hosts.py": "27eb081e5b394cfaa51266d614368439ed2ed869811a37c997e7477f380f1e07",
    "forge/installation.py": "64e311c29efcbc87a062ec571bdda356b954ceb4be10a6d99a0ae07732298008",
    "forge/journeys.py": "62672e06793efae842f4ef3aa91998097f21125f232ade1bf7a6ee179b3f6d26",
    "forge/locks.py": "9810b84e13ee0c6adda270756d73aa5a2abd7c6c43746dc3babe03c12130999a",
    "forge/markdown.py": "8738a3f0c09fd31ded83070516b0ca923439ca1bfe36111036199e63bc7fab28",
    "forge/models.py": "ab08563e2b24bdad65341be3922c34cb9365741146bd3798efddf8209ce2fa56",
    "forge/mutable_inputs.py": "6a53308216df66e7da9942347f7d5f5fad04a637d2e479359f80317bf0155749",
    "forge/output.py": "fd0f86680d6f559fc8ed3b926a3251f4787e80691c87d5c27d0e4647161319bd",
    "forge/ownership.py": "7dfda3deeb6f1c0e19ce9d1636507f628808ad4fbd9385e58dda8dc95e8fcca4",
    "forge/pinners.py": "6f5948c2d379fea95f67b6d1b5a6833c257e0c71101145ddb3b12a820afb4da3",
    "forge/planning_contract.py": "9097bdb8ec0b0e98ab540912bc9aaa3cc3e251f87eedc54768cb46e4d4101934",
    "forge/planning_snapshot.py": "4e38bb61e6c601cfdea492c1aa74e485792592f9b6594db58ce3fd2d3635d32e",
    "forge/planning_tools.py": "3f4d599e49f380c08282d3239411ab2cb3f322e1d9c94ad39dd3cf6f3c37f38d",
    "forge/plugin_cache.py": "78a040cf3839b0c9db92525d11fcfd208e6a548b5160a8572210fab0ff33d399",
    "forge/policy.py": "06cbb87491a6c497f60fa77722fe1e624a4e379a66e08e0ab2165f4f712667b2",
    "forge/processes.py": "c9dbfda15593d10f7904749252fe3bf05beb069cd3565a9a884ee52e2bd10e66",
    "forge/projects.py": "a90eef583b7b74de856302c6373567dce1ecd2cc603f7b861a2f596f198107b9",
    "forge/prompts.py": "fa667efc561de8e0a6146ce4a53edadad4999e30b87a1a4016f3c8ff2bb319b7",
    "forge/provider_output.py": "780a5f4790ec544976b39139aaeb0399332d4f4b17e7e729d3ae3b056b0956a8",
    "forge/provider_preflight.py": "9a54f3cfe83735517b6e85d0d9d1fbe2e566fd141ecdd8102195617a0d5e8da4",
    "forge/providers.py": "a860f06ae64a25513a409d3fdc846f2c808f95910c8992b69a54088e936977c8",
    "forge/quality.py": "85068579c387aad2273d05d6bd6cb8ad62b29307bce755b96879c1e314b4ad71",
    "forge/recovery.py": "e3ccfd05e6f5d8177be70dcfa0a111c0665c2da876979c3c0437b56edbb1a667",
    "forge/resume.py": "cf1e59818bf932c2cdb70420e100db64b8b483bcb21570439ebc3f0dfa979f8c",
    "forge/scheduling.py": "a76e567b77190860dc5328025fc42067a9c1c537a70fd25af139147d571ca8be",
    "forge/scoring.py": "285c9b3fdedaed00cc5a26687d2dc79f61b2bd2f858bc910c3cbbcaaa230b927",
    "forge/section_groups.py": "601b5bc793fed45477d7cba502c5a008af318045e06f1067821ab87fa0425d61",
    "forge/sections.py": "f236e0929ae1da8ebbca485e4298dc25595b51d97ebdf261ca69611fa6d72959",
    "forge/secure_io.py": "2c529854508436ff083d3a01c1ad97de4b5e5a532c1365b28a173c0cd0401108",
    "forge/session.py": "87d35fb6a68e016f6480d7fa083842022f535e4c5385529202498f71b4bbbc02",
    "forge/sources.py": "3066cd08e6551fc72a95cb34ab6d869c8bb1520700b03f63f47ccb9ac51e8dd6",
    "forge/state.py": "4c47e323d0465be6462d2c7428267cfbdacd07670eed1f4405081ce97db55a2f",
    "forge/state_first.py": "59b50fbb8eb5918b4dae6c125b56947404963f2fdcf3a293957adc1b0c12b7d3",
    "forge/status.py": "c47b9f22f9bd6a5ddad1a4560ce41d6093165a0ee9380017f5dc7e576092385c",
    "forge/storage.py": "0d3dc005f0886def4813936d077009ab78b8f5dd29628138ab3d5936b975c326",
    "forge/team.py": "b7af85ac5ec34b40f32afce669c0637d908f945b7b92c635e7798cc9a5eef1bb",
    "forge/team_cli.py": "d8c11f0c57365472e36aea3aef483db3c1329ae2a6fb3cd96e0cac0d5bb02acd",
    "forge/team_config.py": "3bc8c5ac3a7511449b18f1deca4a0f83c1e784cd6ba08a5c8608832a72c770a9",
    "forge/team_dependencies.py": "60219c09be982e843f2e65c1bd9de0036d7a9938f9ad2742e273dbcd5f936b72",
    "forge/team_git.py": "872d147aadba6090f5afeda10c820a5601f131358f253680f98d251f8836789d",
    "forge/team_plans.py": "2208376c12fc2a3e0c8e3c9fab051cc0b2877517272cefe0735944164e8b3184",
    "forge/team_state.py": "dd198aded0736c0bd80b4d15820cd87f26c76e2443334527fbece7caf6080bee",
    "forge/team_workflow.py": "6aac9c1f481e0a92baa6cdfed179dac221dac2f810de7b2a08148c2b29916c7a",
    "forge/traceability.py": "a237ed8253e96b2080fbf3618c7eacf99ee6fc51f83d9e56fbaa4cde20e8ef4d",
    "forge/transaction_io.py": "1dad8fe6dab8d7d59b4bd12f9bbbd44200d7f661d8d1cc58c43b7cf93524a467",
    "forge/transaction_state.py": "1ee1194d0816d63b3c4afae1ffd21408ed6251a013a50eea934f894a87fc3c8b",
    "forge/unit12_adapter.py": "6319a6178572e603a7ec4767a9650e045af1b9afc3051c697dfb2b0317df553d",
    "forge/validation.py": "2b400186c47b6fae9a5a6349358123111430b67984814feabe33066fa6a38539",
    "forge/verification.py": "3219445b580dde839e1e5b8febf314f383bbe406383d9258de1088e5100fa586",
    "forge/verification_allowance.py": "a380e9271095e919b98ecd24d77e68e01e252897e613190810db6e09ef050c28",
    "forge/workflows.py": "09dcd5fc29d5601145587592b888d1daaae1587e34c8e63d32987c1ba856b514"
}
# END RUNTIME MANIFEST

_runtime = None


def exact_handoff_cli_shape(raw_args: list[str]) -> bool:
    if len(raw_args) != 5 or raw_args[0] != "implement-evidence-handoff":
        return False
    pairs: dict[str, str] = {}
    for offset in (1, 3):
        option = raw_args[offset]
        value = raw_args[offset + 1]
        if option not in {"--implementation-root", "--section"} or option in pairs or not value:
            return False
        pairs[option] = value
    return set(pairs) == {"--implementation-root", "--section"} and pairs["--section"] in {"S26", "S28"}



def load_runtime():
    global _runtime
    if _runtime is None:
        package = bootstrap(RUNTIME_MANIFEST, Path(__file__).absolute(), __name__ + "_runtime")
        package.exact_handoff_cli_shape = exact_handoff_cli_shape
        _runtime = package
    return _runtime


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    handoff = "implement-evidence-handoff" in raw_args
    if handoff and not exact_handoff_cli_shape(raw_args):
        return 2
    try:
        package = load_runtime()
    except ImportError:
        if handoff:
            payload = {
                "schema": "zagrosi-privileged-evidence-handoff-error-v1",
                "purpose": "zagrosi_privileged_evidence_handoff_error",
                "section": raw_args[raw_args.index("--section") + 1],
                "status": "failed", "closed_error_code": "HANDOFF_AUTHORITY_INVALID",
            }
            code = 5
        else:
            payload = {"success": False, "error_code": "implement-source-drift",
                       "message": "Forge runtime sources failed integrity verification. Restore the complete plugin bundle."}
            code = 1
        print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        return code
    cli = importlib.import_module(package.MODULE_NAMES["forge/cli.py"])
    return cli.main(raw_args)


class HostStop(BaseException):
    """SIGTERM from the host; unlike SystemExit, in-process gates cannot record it as a result."""


def run_program() -> int:
    """Run main() as a program, unwinding on SIGTERM so execute() stops its own child group."""
    def stop(signum: int, _frame: object) -> None:
        raise HostStop(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    try:
        return main()
    except HostStop as stopped:
        return stopped.args[0]


if __name__ == "__main__":
    sys.exit(run_program())
