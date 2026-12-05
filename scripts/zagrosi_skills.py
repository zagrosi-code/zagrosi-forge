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
    "forge/actions.py": "99b791ff62ba146b5f1008e4c46991e4e0857b9e38e409d5153d44b38fdd1672",
    "forge/artifacts.py": "b49f272430ac7f906a259b59ce20013febbd03460f47e856ed9997614699875c",
    "forge/attestation.py": "aaeb2259582fc43ba1905e7be51902b63c3793a3d1ebf44274abc67c2a1162cf",
    "forge/attestation_records.py": "d46ac5b9ec0c3e36b2cca527865c7e49365ad8140d1dbdacb6ad2b7e4b4d8909",
    "forge/authority.py": "dc3b592eeb2deba8e5778887f68c1435c4b04a7b215bc6b7f028c8a995563b41",
    "forge/build_measurements.py": "79fe9c3542b39df7dd25ca8052d58e4861a3a334244a4ba2db45b53d640f278f",
    "forge/capabilities.py": "1048d4bf64fff2dfa97f6a10a5346e9a501129d4ac652a1bb37fdd00ea9141ef",
    "forge/certificate.py": "d51d694596a6dd657519996c88890158355a6494b9b7510e89733f3b6fcff4dc",
    "forge/child_process.py": "eb9d2fc2a5b629a6d6fab96940e5c0baa935c78eb5dc2f53effe77eec7dfaf95",
    "forge/cli.py": "618ed5acbff5e6026c8d6f3d41d46180c205b6c1f399bdb6d97449767fc2b43f",
    "forge/codex_config.py": "07ead450d2e93a79cb5167a92af2b03e41bfa5ad6c315429314bff3cbfa4386f",
    "forge/command_args.py": "26db27a341349180d6b9c029be7cf5c1da3108ed14252929d9b2065b32f7a92c",
    "forge/compatibility.py": "2180a7e6242cbd4bc62a395acc478babac4a9101f4ecbc9b15e94527bee038f4",
    "forge/context.py": "707f5bf8f6ce2a47b14fcf44262e59b4350fa0f4f9bea9d617d6e728b2c0c490",
    "forge/context_links.py": "30710002f073d10d868d48435588d1a67c170124357e8d2bc0baec7bd1fd77ce",
    "forge/debugging.py": "c9c29f898ce08e4d6f187063823eaaae10a7f3828ddebd34eb581f25719c4314",
    "forge/decisions.py": "ec0fcbbf9daac01a88badd38d6cfb75ffdfecaf3c2a28781ee57610e51552ed7",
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
    "forge/differential.py": "587cfc5bee6bb5d61015fcdff42246f91b2cdf0b860c4f13f828a30da273050e",
    "forge/diffs.py": "a3cc25333af21fb22ad092869e2864e285dfeadb83728fce1b1da540e6d74a99",
    "forge/direct.py": "229c229aab7b58d395b31f43e687848c9fabb2821a1a06f0a524e41a6d1a5d3e",
    "forge/doctor.py": "dd969b8faa320b1725fa8f0b325d322141c93882cd42326611d4ff9bd3922cfe",
    "forge/evaluations.py": "fc77f143e244a90f355b8a4490e3bd4b43aa217cdd1f38149a1b14e5e83b0f71",
    "forge/evidence.py": "34772c78fda9f3749f944202604a2df4f914523cbc1c5336a6b11e3edd5aec86",
    "forge/example_rounds.py": "80ea2347f2d6273cf2434b14602931869417c619fd16248bb2849cf5405617e8",
    "forge/exhibits.py": "bbbbc7889b6021454c9086ec09ae0f91dab0ccb522aa8cc6220d71b786fd8810",
    "forge/flights.py": "d0632d1e4488088c6d2235d50d6b576965efa675ed98b71e34bcbe400f542519",
    "forge/gates.py": "5fbd9a87344e780bde5b8c990038c0ccec3e8dbb39286e94525878a9b294f3aa",
    "forge/group_evidence.py": "f633b27d85f0c322af1bd3d9d3bad8c51213266b1e0a6738754bc9a5890e4113",
    "forge/guard_shell.py": "90e87d0b9aaff6c9bd2ead929b93974ab4ab66f5fbf125aa11e81792a6660abc",
    "forge/guardrails.py": "733d49682424d17dff36a0d99493232f94e9bc636e68c5af67e8ad352685e8ee",
    "forge/handoff.py": "24161c84f4c9c3df75201ea50958198ab65ec63b4ff567992571b3f6fef241da",
    "forge/handoff_host.py": "e47298e46bdaeb336e6537436cf3c77ce63ce98ab797e3ff1a26749d1a7d023f",
    "forge/handoff_wire.py": "43477d8cc74aa8c015e6f5780ee3daade133182291ce84a99acf0725952bbed0",
    "forge/hooks.py": "15878173a1b206916a921e07c233eb48bc0ee0357c7d950ffaf0830e6c8cdb93",
    "forge/hosts.py": "81a63b099751a6066022cbf9b70f7665b00fe4e61b8b9b5a48ba71323a7a717c",
    "forge/installation.py": "578e745c31012981f1e13ea7b4c68727ac747296cd889c4856d2435669fe3a33",
    "forge/integrity.py": "7dd421f775f2336a5774bd6a7a54a89067f5850c1ec310652d26fe7e81fa07db",
    "forge/journeys.py": "62672e06793efae842f4ef3aa91998097f21125f232ade1bf7a6ee179b3f6d26",
    "forge/json_schema.py": "757717230e0640caab7832260b31a5f0f5ccb8f77215aded9eed8437b0f74971",
    "forge/lessons.py": "19acf34c09d1dd021c0884531754ed62e967cab5f8483987cfe75f2bc64bc408",
    "forge/locks.py": "6e397a9f89373971dcac166c0fb71b14f8e736acac26d49ad99903fbcc9c7ff1",
    "forge/markdown.py": "4142cde8376145fe43c3ad8b31fec40706c98bcc68bd65366fcaea4af02d65a9",
    "forge/models.py": "e5d323db12a99ab56fdb9cfae4cbb14130c6b71ef2cd6e10b270f5bc7cd155d8",
    "forge/mutable_inputs.py": "37216c2839d8687980236be58d51e7fecd7d450f92053c23ae6e7b2a09deeafd",
    "forge/mutants.py": "1ed8a0e9b9dddf1797637b0a56e2b9d591b1897e4b4c44215fe307a9b1167df7",
    "forge/mutation.py": "4ae1d1d55e42141b832b183d14def9bb57604fa66b57db5ecf308c6b7a33e1b5",
    "forge/output.py": "b65561f791b59e0a097702c239a509f8789b1b6285306bf77e9a24e258db01c9",
    "forge/ownership.py": "5bd6dceb29dc38eeda347540c36536987d4c162ffe1ccfa31591fdd90ee449a9",
    "forge/pinners.py": "6f5948c2d379fea95f67b6d1b5a6833c257e0c71101145ddb3b12a820afb4da3",
    "forge/planning_contract.py": "5067f56da6368417285072153dbe3504e233e33ae062b5cf11eededcfecf7fd3",
    "forge/planning_snapshot.py": "4e38bb61e6c601cfdea492c1aa74e485792592f9b6594db58ce3fd2d3635d32e",
    "forge/planning_tools.py": "3f4d599e49f380c08282d3239411ab2cb3f322e1d9c94ad39dd3cf6f3c37f38d",
    "forge/plugin_cache.py": "78a040cf3839b0c9db92525d11fcfd208e6a548b5160a8572210fab0ff33d399",
    "forge/policy.py": "82537f5df3fdc56215c749641ffca4bd045c8322af6891b0d98cac438e27b16d",
    "forge/probe_runner.py": "e394d0764e1083c3a5adc12ac8010f2f15b32d3a286777f7461af846856400d5",
    "forge/processes.py": "c9dbfda15593d10f7904749252fe3bf05beb069cd3565a9a884ee52e2bd10e66",
    "forge/projects.py": "b7cb55a46fdfcc6a0dd144c0a248a846bc45f63cd2e7fa7ce9b8c84c56160006",
    "forge/prompts.py": "10b2ee336c87a68e570d53cb658401a4190240e8fbf707c4600d3dd353db3c6c",
    "forge/proof_inputs.py": "e058457e35dbf0c66915bfa1d518449f8940cdaf3e4c36b4fb3fb32ebfce0323",
    "forge/provenance.py": "42f545401782bf64ed66d74560573783ac1ac42e1bda8f539e2ea709e137eaab",
    "forge/provider_antigravity.py": "5da278d70399ee4c77a9d7d778ecca34cae4ecc99cdea43c87d0dd17eaad7d8f",
    "forge/provider_http.py": "42fa78db3c1aee2cf9a5b51a0a366e551f9aa9b9ca08e155d6dc2f2c675ff332",
    "forge/provider_ollama.py": "10e1911f0df129ea74338256f849ca412c47dc290da5dab4bde7bc43d9667dae",
    "forge/provider_output.py": "1fa6f05fb6857c93c76807dc4a6db8def26c3ba53a64cd8781029ad02523ba60",
    "forge/provider_preflight.py": "4269496bcb25ac507d5fcef3eeeb51aafce1bd007acada4c8e2a2a6ef9033a23",
    "forge/providers.py": "32c1486a3893e143413a7bd6e9c43c39d151b6ee01a046c9405bfa0ac0d8df02",
    "forge/quality.py": "68ee40afb7527f875e6d71d21226045c755911ce663eff2d88d526e5fdc32d75",
    "forge/reanchor.py": "3ad887442483c08a7047ee6fe79a871766f0f295e05cb440a3c136a12ca2ea86",
    "forge/recovery.py": "e3ccfd05e6f5d8177be70dcfa0a111c0665c2da876979c3c0437b56edbb1a667",
    "forge/red_runs.py": "74eaa12b8d88721da4f58b606ad5424e6362a9a4f77fc5a25bc22213b2ac9985",
    "forge/resume.py": "f7b4135efdc01c7e22a5eabc99990aca95e2f246d06cefc1ac085a8219a2b173",
    "forge/review_findings.py": "4e874b66979757895ab1e2fd3df20149cafe19ff80338b84146357ff49abf7fc",
    "forge/review_map.py": "f124d0eac16039121226c66b4d7bc88cdeaa8cd9e31599457b7aec3ed85f2719",
    "forge/review_packet.py": "8be8ed8a8f4903c63179ba39b0ce380d3bccc98cb350835acde9767d121cdb89",
    "forge/rule_sources.py": "d84dfe822d3d799556c0c6ef160a09e0b25e6819654b0871cbf77283aa447e04",
    "forge/rules.py": "2d9f027cb9300e9d49d060810d28a54f75fe255c6343c814375ec66ca5dce34a",
    "forge/scheduling.py": "36085c7cb319c276179b91cee745ca9577d837f20768bcb5e71aba798eff995c",
    "forge/scoring.py": "c1ed88e4b34b59f0c951334f797f9577296d0a41e56d75132d6280d547155296",
    "forge/sealed.py": "d4ef5d5b4c999c3e1546cf41e67f148af69669df478449d6cfe927e3b3644feb",
    "forge/section_groups.py": "601b5bc793fed45477d7cba502c5a008af318045e06f1067821ab87fa0425d61",
    "forge/sections.py": "f236e0929ae1da8ebbca485e4298dc25595b51d97ebdf261ca69611fa6d72959",
    "forge/secure_io.py": "2c529854508436ff083d3a01c1ad97de4b5e5a532c1365b28a173c0cd0401108",
    "forge/session.py": "87d35fb6a68e016f6480d7fa083842022f535e4c5385529202498f71b4bbbc02",
    "forge/sources.py": "36d36b03e1088560c1ef35bcc43d6665e9921ac039dfa19fce40def000254840",
    "forge/state.py": "41b719a3e081fc0beaff0f4b207f28b1d816e4d30248ea4de0e9d1291c036bb6",
    "forge/state_first.py": "83d5cd40b162016b984c4503593189e78322a6596db11ff08d88319e25bdc1f4",
    "forge/status.py": "70c0d966276ded7a39f8859310c16c2f3ff2ccf7862eabf30dafc1f795c37a30",
    "forge/storage.py": "c3b509c18e134939c20be999f07ce70ab1e099517a5e5e13d2024c92d1134752",
    "forge/team.py": "9475bcbadb1a92ad7b3cab7a768c5fef35cbb143ae815105d8dfc15750797d05",
    "forge/team_cli.py": "7431f2c5264c32b31c317e1f27670afd66c10559692355ff0f34ed4fa2b836d1",
    "forge/team_config.py": "9abdea13d1f3840d49f2fb73dfff722969dbe154843d03f37086e18bfe515d80",
    "forge/team_dependencies.py": "60219c09be982e843f2e65c1bd9de0036d7a9938f9ad2742e273dbcd5f936b72",
    "forge/team_git.py": "0e0cc1489f5d60b89f2893f0bab1bc84b426c228074caf6eca6deb9ef84c52ee",
    "forge/team_plans.py": "f50b7233559c9931e654fe10a63fba0cde3253fabee26ec7c3625f4f83213050",
    "forge/team_state.py": "6958a2b08aabf39032dfa4f94bf59e66c3938ea7c897f20c768a20ccfd655928",
    "forge/team_workflow.py": "f34b8ab11e25bba2ef2b9edc4d2845a43cb38dccaf5c099e5f2d99a644ce8c4a",
    "forge/traceability.py": "30a9d61f074921d7cd900952405739081771b5218703293baba044c8ac2e7ea4",
    "forge/transaction_io.py": "1dad8fe6dab8d7d59b4bd12f9bbbd44200d7f661d8d1cc58c43b7cf93524a467",
    "forge/transaction_state.py": "1ee1194d0816d63b3c4afae1ffd21408ed6251a013a50eea934f894a87fc3c8b",
    "forge/unit12_adapter.py": "e46f06441ddce35225be69ea559ce910b9b71c5fa5d0c5f0e98677fd8298ba36",
    "forge/usage.py": "11d22d29a7236c59355af5276077f8dfef0d63d29a7ccb23190746b0f35a9b82",
    "forge/validation.py": "1e3e795f6f0756c5dff70a0ce9b3f21d850089bf69410cee7cac59083207069e",
    "forge/verification.py": "9e950a87f539703db7fbeb7b80b26bf2897baaefcb9e50ccf82bb2fd5bdc7d63",
    "forge/verification_allowance.py": "a380e9271095e919b98ecd24d77e68e01e252897e613190810db6e09ef050c28",
    "forge/why.py": "1e33d0ecc70815fcb605d97a04d2c0039ddaa799e89577d4eec2bb1aa46e288b",
    "forge/workflows.py": "b1c581cef1fc09e7771c5867c4e1993124d7b217f91454a04c77411bc7b5147d",
    "forge/wrong_versions.py": "26d9053e54dcfb4ad6eeb8624223126ef9e3956b224d130acfa0ee6f52fde567"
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


GUARD_INPUT_LIMIT = 32 * 1024 * 1024  # The guard reads at most this much of an event.


def guard_unavailable() -> int:
    """The guard's answer while the runtime fails its integrity check: a deny for every PreToolUse call, so a
    changed install never lets calls through unchecked, and nothing for other events. It logs nothing."""
    try:
        event = json.loads(sys.stdin.buffer.read(GUARD_INPUT_LIMIT + 1))
    except ValueError:  # Unreadable input is denied, as the guard denies it.
        event = None
    fields = event if isinstance(event, dict) else {}
    name, tool = fields.get("hook_event_name"), fields.get("tool_name")
    if isinstance(name, str) and name != "PreToolUse":
        return 0
    reason = (f"nicodeen guardrails denied this {tool if isinstance(tool, str) else 'tool'} call:\n- guard-error: "
              "the guard could not load, because nicodeen's runtime files fail their integrity check. To allow: the "
              "user reinstalls nicodeen, or in a nicodeen checkout runs python3 tools/update_runtime_manifest.py.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))
    return 0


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
        elif raw_args[:3] == ["hooks", "run", "guard"]:
            return guard_unavailable()
        else:
            payload = {"success": False, "error_code": "implement-source-drift",
                       "message": "nicodeen runtime sources failed integrity verification. Restore the complete plugin bundle."}
            code = 1
        print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        return code
    if raw_args[:3] == ["hooks", "run", "guard"]:  # Hosts run it before each matched tool call; keep it light.
        return importlib.import_module(package.MODULE_NAMES["forge/hooks.py"]).run_guard(raw_args[3:])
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
