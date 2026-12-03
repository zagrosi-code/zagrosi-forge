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
    "forge/actions.py": "7cd4a60adef44adcd2915ec261db76d1d3def68de3a5a3e2ccd2f061aa8fc790",
    "forge/artifacts.py": "513c1faf1f331b920de647769c7af0e56e4d7819918fe7e20f27235a54bf51bd",
    "forge/attestation.py": "c593f3731d8f65796a5c65d14689a35d609c397925f5b37b273e1ce3ef484230",
    "forge/attestation_records.py": "b203faff626662fe52d1d6a0da5e0b0779aae758429a4d40aa6d3288ff2a92d1",
    "forge/authority.py": "dc3b592eeb2deba8e5778887f68c1435c4b04a7b215bc6b7f028c8a995563b41",
    "forge/build_measurements.py": "175ec1c8426e2c3ae5edc49d0e77eacbc348ff835e75322105a388ef6aeb1020",
    "forge/capabilities.py": "6d75a2f1587db96cc61bd1c9a9c591ef8e7bc61e9c0b4e9f08f75709b233ff2a",
    "forge/child_process.py": "eb9d2fc2a5b629a6d6fab96940e5c0baa935c78eb5dc2f53effe77eec7dfaf95",
    "forge/cli.py": "03a694469375305bcaccd2bc5b3e6d3bdf287ba43e1c175a60786d22f5eb3969",
    "forge/codex_config.py": "07ead450d2e93a79cb5167a92af2b03e41bfa5ad6c315429314bff3cbfa4386f",
    "forge/command_args.py": "26db27a341349180d6b9c029be7cf5c1da3108ed14252929d9b2065b32f7a92c",
    "forge/compatibility.py": "067e220d73d3a474ead9a60ed755b914ce82bc3dd0e1941ecc43087a79253576",
    "forge/context.py": "b1082b27c179cc3a653a87a27c6dec773c6cc1055b32e35b7b9de7438d000ef7",
    "forge/context_links.py": "f25cb14325975797f4b187dbb3c6f3d54cb03e84e9700114c455d95103a11004",
    "forge/debugging.py": "653094ccfd048f0fcff64050e1a9b9d1b666e5c3bc1ad5c746d5aa1e1c97180d",
    "forge/decisions.py": "ff6bbf5ad76416b25b771ba00e57651f9968dfe3cf78402ac3b1f9ca2c1e7c21",
    "forge/delivery.py": "836bc1fb6fd465b50435c7e9555aa27b2470ac9be6ef8d99d2cf5e9acda4b360",
    "forge/delivery_artifacts.py": "7195dcb682cb51143e90dfd630ee8d1ad9f6cb8866204b4b31b37b52532c5169",
    "forge/delivery_cli.py": "5a9d51afe273d52e414d37eac0b269a0c02f8474cc11da7544d5ba75a214c13a",
    "forge/delivery_group.py": "78b09f71ec06fc621089ef9ea6518f1d9562538a37cedef8352a8f977cba62f1",
    "forge/delivery_stages.py": "ba7e340ccd293b1fa8b265ab742b8bb32a7a1b7afae38d7faf12fde16fa6de95",
    "forge/delivery_summary.py": "387d882d551c27dd7773075f8687b4448189cc3497a95e8a42373cd58a057a3d",
    "forge/detached_authority.py": "64af8bc7521a0d4f21c1aca0099fb34aaed157b7a64400243e2f8ba6920a8536",
    "forge/detached_context.py": "0ecc75152bd3a1ab8004869eb0e442593ead9c0f6b9a10ea1656dca0482f8fc9",
    "forge/detached_contract.py": "e7b1cf792a0a372013b57d117a2b2c060b8933e1cc61d7287c597daf88f82c6f",
    "forge/detached_progress.py": "5956d9bda2fc712556e57137e58e18973662651ffabe39a5ff31ce76c907f800",
    "forge/detached_record.py": "abf498bad1d7d4f014f5d41df9c422dfa0723df8b8047278209e36c300665a3b",
    "forge/detached_setup.py": "38d68994c6eb081110e808deea3bc75ce77544c9100bc0ad6e52531aafa520c4",
    "forge/detached_state.py": "e10cc0434b466ee3e0d275a90772a9f12021c574fd90115d134f4e41cae6b1e8",
    "forge/diffs.py": "ef1ffc67d24fd81f43d62f72b5e4fd189ca489906731866c80d0e50682afc46c",
    "forge/direct.py": "5e87c4a893ccbacc6d68780a12dad693b8d47fb16227fc17ce9e7d5f753af36e",
    "forge/doctor.py": "dd969b8faa320b1725fa8f0b325d322141c93882cd42326611d4ff9bd3922cfe",
    "forge/evaluations.py": "fc77f143e244a90f355b8a4490e3bd4b43aa217cdd1f38149a1b14e5e83b0f71",
    "forge/evidence.py": "34772c78fda9f3749f944202604a2df4f914523cbc1c5336a6b11e3edd5aec86",
    "forge/example_rounds.py": "6f936c4dab1fdf501caaed7fcf339000cd6ec961b5ce2905abf5e01476dee10c",
    "forge/flights.py": "62de2028d63f04b155c7e5763b084422f21f32880aef2968c2eaaba9b3ff98b6",
    "forge/gates.py": "5fbd9a87344e780bde5b8c990038c0ccec3e8dbb39286e94525878a9b294f3aa",
    "forge/group_evidence.py": "f633b27d85f0c322af1bd3d9d3bad8c51213266b1e0a6738754bc9a5890e4113",
    "forge/handoff.py": "24161c84f4c9c3df75201ea50958198ab65ec63b4ff567992571b3f6fef241da",
    "forge/handoff_host.py": "e47298e46bdaeb336e6537436cf3c77ce63ce98ab797e3ff1a26749d1a7d023f",
    "forge/handoff_wire.py": "43477d8cc74aa8c015e6f5780ee3daade133182291ce84a99acf0725952bbed0",
    "forge/hosts.py": "81a63b099751a6066022cbf9b70f7665b00fe4e61b8b9b5a48ba71323a7a717c",
    "forge/installation.py": "ae7f1fe0cc4d7a445016933f5cc7575f186ff9fd53a39fe4e43c47824f7a4b8c",
    "forge/integrity.py": "0c10a6049988d91d621abf00b5c7bc8b81a2a750b32e53722571ecf781d30ec4",
    "forge/journeys.py": "62672e06793efae842f4ef3aa91998097f21125f232ade1bf7a6ee179b3f6d26",
    "forge/json_schema.py": "d8e49610f99a28908a87fe00c8c4c2e28c6f8aab8e822be5fff9f39f4bd08fdb",
    "forge/lessons.py": "659e10c16ea2d4578443fd5788ba807e98bdcf0d0c61fd8d53f74c75ec6db6f8",
    "forge/locks.py": "6e397a9f89373971dcac166c0fb71b14f8e736acac26d49ad99903fbcc9c7ff1",
    "forge/markdown.py": "80aa2251ebaf4a4f5a4c1732e7baf41a38248827620153cdf35282a1f8f0d82b",
    "forge/models.py": "e5d323db12a99ab56fdb9cfae4cbb14130c6b71ef2cd6e10b270f5bc7cd155d8",
    "forge/mutable_inputs.py": "c3ad3d298854196b16f391339f2ee1ac2b096af41a135f71570c5f82f74f37ec",
    "forge/mutants.py": "c3caa0961c033743f942207fee3e65b93f9fe990483c58013411d42bfdca402f",
    "forge/mutation.py": "ee20d63b279db9bd497cbb7ee13e98da8c7ad4c8ce83395b98037e13c1a3c1eb",
    "forge/output.py": "9c7f20d492b035b4e5a20dff1d7a768fc6b47b5ad9854a1441fe57e7aadc190b",
    "forge/ownership.py": "5bd6dceb29dc38eeda347540c36536987d4c162ffe1ccfa31591fdd90ee449a9",
    "forge/pinners.py": "6f5948c2d379fea95f67b6d1b5a6833c257e0c71101145ddb3b12a820afb4da3",
    "forge/planning_contract.py": "abf8aab7bff88147a77a87167e4883cc71c33d5a699415237121c9f4a0738995",
    "forge/planning_snapshot.py": "4e38bb61e6c601cfdea492c1aa74e485792592f9b6594db58ce3fd2d3635d32e",
    "forge/planning_tools.py": "3f4d599e49f380c08282d3239411ab2cb3f322e1d9c94ad39dd3cf6f3c37f38d",
    "forge/plugin_cache.py": "78a040cf3839b0c9db92525d11fcfd208e6a548b5160a8572210fab0ff33d399",
    "forge/policy.py": "fe41ab98a0665e160bcd6208196d7d577c5f95bc70915932b32b22c12f83879e",
    "forge/processes.py": "c9dbfda15593d10f7904749252fe3bf05beb069cd3565a9a884ee52e2bd10e66",
    "forge/projects.py": "b7cb55a46fdfcc6a0dd144c0a248a846bc45f63cd2e7fa7ce9b8c84c56160006",
    "forge/prompts.py": "10b2ee336c87a68e570d53cb658401a4190240e8fbf707c4600d3dd353db3c6c",
    "forge/proof_inputs.py": "575fc7e5f0bfeb8d60553b8a7143570396b8a6926f67fcf24ac7bc8617f4ee63",
    "forge/provider_output.py": "780a5f4790ec544976b39139aaeb0399332d4f4b17e7e729d3ae3b056b0956a8",
    "forge/provider_preflight.py": "9a54f3cfe83735517b6e85d0d9d1fbe2e566fd141ecdd8102195617a0d5e8da4",
    "forge/providers.py": "dffa370fe37b8d43d1c515863e771b73a2119aa555843beabd008fc7072b839c",
    "forge/quality.py": "68ee40afb7527f875e6d71d21226045c755911ce663eff2d88d526e5fdc32d75",
    "forge/recovery.py": "e3ccfd05e6f5d8177be70dcfa0a111c0665c2da876979c3c0437b56edbb1a667",
    "forge/resume.py": "cf1e59818bf932c2cdb70420e100db64b8b483bcb21570439ebc3f0dfa979f8c",
    "forge/review_map.py": "4e81f561d3d11fd98a2e382b75c41289b8978ff7273ee0efeefd77172c4398d5",
    "forge/scheduling.py": "0bae9f686b77e1167ff0e433d176030b20d0b67f800f0534a21f288a382e789d",
    "forge/scoring.py": "fc8918e50a8f41ff9ef5cc708f7ff6e6be3744035fbfeb7d7dad877e366d0ad3",
    "forge/sealed.py": "9c66c038d5b8af3c8ad41cab52a73895442f3f1a7ca413c594ee05254c63e2cd",
    "forge/section_groups.py": "601b5bc793fed45477d7cba502c5a008af318045e06f1067821ab87fa0425d61",
    "forge/sections.py": "f236e0929ae1da8ebbca485e4298dc25595b51d97ebdf261ca69611fa6d72959",
    "forge/secure_io.py": "2c529854508436ff083d3a01c1ad97de4b5e5a532c1365b28a173c0cd0401108",
    "forge/session.py": "87d35fb6a68e016f6480d7fa083842022f535e4c5385529202498f71b4bbbc02",
    "forge/sources.py": "01a4c5239d9ebfb335413355bd273ec4877e7c0d71f02b7bffbc16d815e0d815",
    "forge/state.py": "6d3b10ff62fa25957e13dbfa8c577601f1b3c8b205a96cafb20960a9cec600b2",
    "forge/state_first.py": "d7e85856ae4c7b3fd0bd3c0b763ad5781931df3414e9338175a9990542cea61f",
    "forge/status.py": "5004a8f6e743ed4bad109a6ef18969c3af191604c10f5191009de05f12d8492f",
    "forge/storage.py": "5df9bbdec563ceb38a9234c527aeb11ea1128abb10b672095fcc07a180e85a5f",
    "forge/team.py": "9475bcbadb1a92ad7b3cab7a768c5fef35cbb143ae815105d8dfc15750797d05",
    "forge/team_cli.py": "7431f2c5264c32b31c317e1f27670afd66c10559692355ff0f34ed4fa2b836d1",
    "forge/team_config.py": "a2c308f2db8adbd55bd04d5dc4f7847bfafa4e47e041166af5530d299ba1c22e",
    "forge/team_dependencies.py": "60219c09be982e843f2e65c1bd9de0036d7a9938f9ad2742e273dbcd5f936b72",
    "forge/team_git.py": "0e0cc1489f5d60b89f2893f0bab1bc84b426c228074caf6eca6deb9ef84c52ee",
    "forge/team_plans.py": "2208376c12fc2a3e0c8e3c9fab051cc0b2877517272cefe0735944164e8b3184",
    "forge/team_state.py": "6958a2b08aabf39032dfa4f94bf59e66c3938ea7c897f20c768a20ccfd655928",
    "forge/team_workflow.py": "f1882b3ccf5e19c23b0acb21f0710fc2cb7d365a09a5967666b7e2bfd5c3470c",
    "forge/traceability.py": "130bdbba7b830d81bb894a85f9c436138f6fe0c4e1416c2345b9f958d4cf3227",
    "forge/transaction_io.py": "1dad8fe6dab8d7d59b4bd12f9bbbd44200d7f661d8d1cc58c43b7cf93524a467",
    "forge/transaction_state.py": "1ee1194d0816d63b3c4afae1ffd21408ed6251a013a50eea934f894a87fc3c8b",
    "forge/unit12_adapter.py": "e46f06441ddce35225be69ea559ce910b9b71c5fa5d0c5f0e98677fd8298ba36",
    "forge/validation.py": "45b6a17f9a300c03c1459c57f1212dcd8ef4f3802c751e184d986da6b84508c5",
    "forge/verification.py": "acd94da95112e3291cae9ea353acf75dd8852c5e75171f888b6840436bc24e59",
    "forge/verification_allowance.py": "a380e9271095e919b98ecd24d77e68e01e252897e613190810db6e09ef050c28",
    "forge/workflows.py": "6136adccb95ab07dc930017b34918ad6bd7dcf16a3ec2f598222f5b95714cb26"
}
# END RUNTIME MANIFEST

_runtime = None


def selects_handoff(raw_args: list[str]) -> bool:
    """Whether argparse would run implement-evidence-handoff: top-level options take no values."""
    for index, arg in enumerate(raw_args):
        if arg == "--":
            return raw_args[index + 1:index + 2] == ["implement-evidence-handoff"]
        if not arg.startswith("-"):
            return arg == "implement-evidence-handoff"
    return False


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
        package.selects_handoff = selects_handoff
        _runtime = package
    return _runtime


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    handoff = selects_handoff(raw_args)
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
                       "message": "nicodeen runtime sources failed integrity verification. Restore the complete plugin bundle."}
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
