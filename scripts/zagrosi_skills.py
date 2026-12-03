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
    "forge/actions.py": "613302543edd30a8fd185f5e0a8da924ee56d3479132578cbb332a6641252095",
    "forge/artifacts.py": "ba68ccc8ef18b95efd65a9d393c25fc01d4ecf14e86d22a60ca2e57486d002a6",
    "forge/attestation.py": "840b5928621c7b248e1264777681b89b45ff3aa4308eb97e4518ceed300caed7",
    "forge/attestation_records.py": "ca630ca39a25c0f5431400f14c1a2635efd5b8a2555e9727d0abb0ed30fc35cf",
    "forge/authority.py": "dc3b592eeb2deba8e5778887f68c1435c4b04a7b215bc6b7f028c8a995563b41",
    "forge/build_measurements.py": "6ff2d3ac787003271ddfdc51e29d17836498d75947663bbd05ebd77299e76fa8",
    "forge/capabilities.py": "ebef1571dc7a3c2a2ea5a2559270e4fda63effc0aedfcd69e732332df1d1b10a",
    "forge/certificate.py": "0ce27d817c151c06784394a95e7b597cddf9df7f9b030ca2bc8ec824fa37f870",
    "forge/child_process.py": "eb9d2fc2a5b629a6d6fab96940e5c0baa935c78eb5dc2f53effe77eec7dfaf95",
    "forge/cli.py": "f426df302f456584a9cb054525eefbf24211458cb7615571e1eb05d805cc3258",
    "forge/codex_config.py": "9df770ee4f828c1664aa9a66beb2ec8ea73da8923ba84257350acfd031414ae9",
    "forge/command_args.py": "26db27a341349180d6b9c029be7cf5c1da3108ed14252929d9b2065b32f7a92c",
    "forge/compatibility.py": "c9c7159f6605d5f79378db7f3694cda7fbce9020abc6a773483c7aa632b58d4b",
    "forge/context.py": "d3ebde3c5384977ba62712d01ec84c766643f67adade93e62940c6e67cebc179",
    "forge/context_links.py": "6d65ec76f0b4e6f741bd61f89905f61bdc548599616958aeb6f7c0f4230932c0",
    "forge/debugging.py": "aaa5e9cd2f3c9904134d5720fbf4bf1d0d89ad936a665acac8a443863da1fa9a",
    "forge/decisions.py": "83b2000dbe36a5163a48da50d4392a85b0293415d766e69cd7ce1c316e528343",
    "forge/delivery.py": "836bc1fb6fd465b50435c7e9555aa27b2470ac9be6ef8d99d2cf5e9acda4b360",
    "forge/delivery_artifacts.py": "7195dcb682cb51143e90dfd630ee8d1ad9f6cb8866204b4b31b37b52532c5169",
    "forge/delivery_cli.py": "5a9d51afe273d52e414d37eac0b269a0c02f8474cc11da7544d5ba75a214c13a",
    "forge/delivery_group.py": "78b09f71ec06fc621089ef9ea6518f1d9562538a37cedef8352a8f977cba62f1",
    "forge/delivery_stages.py": "ba7e340ccd293b1fa8b265ab742b8bb32a7a1b7afae38d7faf12fde16fa6de95",
    "forge/delivery_summary.py": "387d882d551c27dd7773075f8687b4448189cc3497a95e8a42373cd58a057a3d",
    "forge/detached_authority.py": "059cbcc328d299aed829d1e0e8c04685250bd0d213455cf3b265980e7971d0c8",
    "forge/detached_context.py": "0ecc75152bd3a1ab8004869eb0e442593ead9c0f6b9a10ea1656dca0482f8fc9",
    "forge/detached_contract.py": "d849defa1e34ac3c1f24c2a45a4002851a84edd97b69ddc68728750d0dc542ef",
    "forge/detached_progress.py": "44f3a91eeca69b209c69a9a5c56677e27f89dba9586d3a7d05a3c83ab8b8e8a4",
    "forge/detached_record.py": "8a4d5725e8312a1e025152e1d35c20c08e1be09c97c326bd31752a9dce935632",
    "forge/detached_setup.py": "9e7f6e329ccd46ba17d8ef39b235668e41bc73ec3205461737a582e4044081f7",
    "forge/detached_state.py": "6a14bff32d2c3d2a93adef7c23a9230b36002db71f8234e04289eeae84fe661e",
    "forge/differential.py": "1c44833e9f33cf05b13688bf3298369a0141ee78a529ac84050eed4b591427ef",
    "forge/diffs.py": "ef1ffc67d24fd81f43d62f72b5e4fd189ca489906731866c80d0e50682afc46c",
    "forge/direct.py": "5e87c4a893ccbacc6d68780a12dad693b8d47fb16227fc17ce9e7d5f753af36e",
    "forge/doctor.py": "f312f65bf653d12d8ce8f16e2e1cfa02e48b6b4a77d28a1c78d636b63cbb7aaf",
    "forge/evaluations.py": "302b70123f249a29d5e15b082b55335be1cc7e1ee5c4ce69514cc41bb2fe93ff",
    "forge/evidence.py": "34772c78fda9f3749f944202604a2df4f914523cbc1c5336a6b11e3edd5aec86",
    "forge/example_rounds.py": "6f936c4dab1fdf501caaed7fcf339000cd6ec961b5ce2905abf5e01476dee10c",
    "forge/flights.py": "494ceff1f33f6af13d756616702fe34b39a30511d501db876ed938f469e3a1db",
    "forge/gates.py": "5fbd9a87344e780bde5b8c990038c0ccec3e8dbb39286e94525878a9b294f3aa",
    "forge/group_evidence.py": "47f3d70460767799b99b3f22982d82a30440647cb1eaef95dca2b8a0660b540a",
    "forge/handoff.py": "24161c84f4c9c3df75201ea50958198ab65ec63b4ff567992571b3f6fef241da",
    "forge/handoff_host.py": "e47298e46bdaeb336e6537436cf3c77ce63ce98ab797e3ff1a26749d1a7d023f",
    "forge/handoff_wire.py": "43477d8cc74aa8c015e6f5780ee3daade133182291ce84a99acf0725952bbed0",
    "forge/hooks.py": "254bd1fe3e8c4e8827c0c89d28abddeafb58e53aa61c682d9961f12cb3e2810c",
    "forge/hosts.py": "27eb081e5b394cfaa51266d614368439ed2ed869811a37c997e7477f380f1e07",
    "forge/installation.py": "5c878a0491386e0a24382082b3b4acf505365e5a20a6ded570d49284bf771b3c",
    "forge/integrity.py": "2e31e12f9b49393f83be4d929c6e4444e3772d30a016933b15ffcd84cb098eb9",
    "forge/journeys.py": "62672e06793efae842f4ef3aa91998097f21125f232ade1bf7a6ee179b3f6d26",
    "forge/json_schema.py": "d8e49610f99a28908a87fe00c8c4c2e28c6f8aab8e822be5fff9f39f4bd08fdb",
    "forge/lessons.py": "1b1d4b101fa8e31a4f09adc65c58b3c01872b4e4dece0ce90a2bd9285205be9b",
    "forge/locks.py": "6e397a9f89373971dcac166c0fb71b14f8e736acac26d49ad99903fbcc9c7ff1",
    "forge/markdown.py": "cf85b1da28156e871a7a3b6766dd3c417a665ffccfaa4d0a6f433acc34d7f578",
    "forge/models.py": "939f0ff5b2936143e7265657dd51f3fc757d02a85cf68b796e8b939100efafec",
    "forge/mutable_inputs.py": "d0fc05f2d3a7040ee1c3b2193f3fae1be8525713c71501c5bfecaf0f0e7c0aad",
    "forge/mutants.py": "c3caa0961c033743f942207fee3e65b93f9fe990483c58013411d42bfdca402f",
    "forge/mutation.py": "cc3ed325692a9b72a3aa5ce956ebe3d0b8258171702c077c45ee6ba51ef92bc1",
    "forge/output.py": "5b673b3bd9f4e9cef50c1c26cd053bcc129f0c5d57d6a94044a282fbe9657e29",
    "forge/ownership.py": "5bd6dceb29dc38eeda347540c36536987d4c162ffe1ccfa31591fdd90ee449a9",
    "forge/pinners.py": "6f5948c2d379fea95f67b6d1b5a6833c257e0c71101145ddb3b12a820afb4da3",
    "forge/planning_contract.py": "a0955743df29a35c70200b5a7ddeb41e32f7260fd381d6b54750ddd0548a853a",
    "forge/planning_snapshot.py": "4e38bb61e6c601cfdea492c1aa74e485792592f9b6594db58ce3fd2d3635d32e",
    "forge/planning_tools.py": "08e6ec098d3f81ccb7dafb165bc59236da899a8ecee2b7ae06ab468dca73b64e",
    "forge/plugin_cache.py": "78a040cf3839b0c9db92525d11fcfd208e6a548b5160a8572210fab0ff33d399",
    "forge/policy.py": "8b2d66df1626074339758e174ffe21b89d76d743cdc3ca07e4357883eb03575c",
    "forge/probe_runner.py": "e394d0764e1083c3a5adc12ac8010f2f15b32d3a286777f7461af846856400d5",
    "forge/processes.py": "c9dbfda15593d10f7904749252fe3bf05beb069cd3565a9a884ee52e2bd10e66",
    "forge/projects.py": "bc0735a8a4d04379c6d1c8d0b58d6c7f98bba1d709bda1bf4308af64932618b5",
    "forge/prompts.py": "fa667efc561de8e0a6146ce4a53edadad4999e30b87a1a4016f3c8ff2bb319b7",
    "forge/proof_inputs.py": "575fc7e5f0bfeb8d60553b8a7143570396b8a6926f67fcf24ac7bc8617f4ee63",
    "forge/provenance.py": "b4f3bc3be7cedb5cce70cdcd11b0a29216d106eb1e96359669d34c146908085d",
    "forge/provider_output.py": "780a5f4790ec544976b39139aaeb0399332d4f4b17e7e729d3ae3b056b0956a8",
    "forge/provider_preflight.py": "9a54f3cfe83735517b6e85d0d9d1fbe2e566fd141ecdd8102195617a0d5e8da4",
    "forge/providers.py": "a860f06ae64a25513a409d3fdc846f2c808f95910c8992b69a54088e936977c8",
    "forge/quality.py": "4148b224bd75a930c7b8d5f80ea13961b2acc073eb21b82da3cb496b91e4e6ff",
    "forge/recovery.py": "e3ccfd05e6f5d8177be70dcfa0a111c0665c2da876979c3c0437b56edbb1a667",
    "forge/resume.py": "7850f8dd67c7787cc9be20250db1877babf30d783148e807d5f13f7ee2ebfa0a",
    "forge/review_map.py": "ef42e041ec4a7cd020f0e2c22f1338a8799cacec597435d469989c33e089c186",
    "forge/scheduling.py": "14a897bfb4555f8a335de876ea1de1202875ab435a365fbcb12677a77ad2debd",
    "forge/scoring.py": "f8dbdb555a96e5c4f7ba009d4eaecb3c01fad07cd2bc262706da61ee65313439",
    "forge/sealed.py": "29ea29e712e7ac955052160d912a5d75e7b41cabdffdc67519c24be7434ed1bf",
    "forge/section_groups.py": "601b5bc793fed45477d7cba502c5a008af318045e06f1067821ab87fa0425d61",
    "forge/sections.py": "f236e0929ae1da8ebbca485e4298dc25595b51d97ebdf261ca69611fa6d72959",
    "forge/secure_io.py": "2c529854508436ff083d3a01c1ad97de4b5e5a532c1365b28a173c0cd0401108",
    "forge/session.py": "87d35fb6a68e016f6480d7fa083842022f535e4c5385529202498f71b4bbbc02",
    "forge/sources.py": "237a9dacfc3d782335e0297993f63afc7e05db160d8e607b05ed955b96065c49",
    "forge/state.py": "ea9a80d42c06a10c07c00f3e7f159febab313eb15ee6fb2c1ff0904277db1e0d",
    "forge/state_first.py": "02f6f5e85f8d4b2562b27655f9076a835886f150a93a35303e8e62d834709394",
    "forge/status.py": "99dbcd0a993deb21d04e4144aa0e6f2d0f11451fc33c6d77623c88e7091c9d74",
    "forge/storage.py": "08d0c4be275e78e26ba93a788a8807ed5e5dc1d648a5fb32e3802e6c40bd2a6b",
    "forge/team.py": "ef5347123a416ccdf4e76ca86db6dc2076534e2807cdc786b60037243a46de3d",
    "forge/team_cli.py": "d8c11f0c57365472e36aea3aef483db3c1329ae2a6fb3cd96e0cac0d5bb02acd",
    "forge/team_config.py": "e4581da413b707678f430dd57cf82743564e47d41260dcdad937130f052eab39",
    "forge/team_dependencies.py": "60219c09be982e843f2e65c1bd9de0036d7a9938f9ad2742e273dbcd5f936b72",
    "forge/team_git.py": "3349efe52aaba34186ed50bb3152da557dd7c0d3058b7fa826f65df102bd70b3",
    "forge/team_plans.py": "f382a3426ed14b37c7b36a77f9477009f18fd2d82629950d130bf30db6f5d57f",
    "forge/team_state.py": "dd198aded0736c0bd80b4d15820cd87f26c76e2443334527fbece7caf6080bee",
    "forge/team_workflow.py": "0329718dd056c6b3dcf2b02778986916e6a78efffe5ba05bc37ad8a61e378599",
    "forge/traceability.py": "5ba884daf209a6c3bf13a0c8834b39bfc42f7e41beeb1bd417b288188dca9be1",
    "forge/transaction_io.py": "1dad8fe6dab8d7d59b4bd12f9bbbd44200d7f661d8d1cc58c43b7cf93524a467",
    "forge/transaction_state.py": "1ee1194d0816d63b3c4afae1ffd21408ed6251a013a50eea934f894a87fc3c8b",
    "forge/unit12_adapter.py": "e46f06441ddce35225be69ea559ce910b9b71c5fa5d0c5f0e98677fd8298ba36",
    "forge/validation.py": "072b5e74b5fa2f3b492fbaea8fb4ce4060a7390dd8beaf992b8e3af102d8fb35",
    "forge/verification.py": "c6ed0ee4fb091a39da112b7b6bede142213a8ffd64360c48fb61253d7e5886dd",
    "forge/verification_allowance.py": "a380e9271095e919b98ecd24d77e68e01e252897e613190810db6e09ef050c28",
    "forge/why.py": "c592ca091a7b076b4948449a9a5c594240ddba713edbb8ba7e76da71a51f0a5c",
    "forge/workflows.py": "f0d68e14dd202d43f1cf003959e8257a9e8e35e64bc019199b376734137709be"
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
