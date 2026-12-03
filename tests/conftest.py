"""Keep isolated verified runtimes alive for their complete test-module lifetime."""

import tempfile

import pytest

from forge_test_helpers import DETACHED_LOCK_ANCHOR_ENV
from runtime_support import runtime_scope


@pytest.fixture(scope="session", autouse=True)
def isolated_native_hosts(tmp_path_factory):
    """Keep host detection and installed-plugin reads independent of the developer's agent session."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path_factory.mktemp("claude-config")))
        for name in ("CLAUDECODE", "CODEX_THREAD_ID", "CLAUDE_CODE_PLUGIN_CACHE_DIR"):
            patch.delenv(name, raising=False)
        yield


@pytest.fixture(scope="module", autouse=True)
def verified_runtime_scope():
    with runtime_scope():
        yield


@pytest.fixture(scope="session")
def detached_lock_anchors(tmp_path_factory):
    return tmp_path_factory.mktemp("detached-lock-anchors")


@pytest.fixture(autouse=True)
def private_detached_lock_anchor(detached_lock_anchors, monkeypatch):
    """Lock a per-test anchor so parallel workers and other suites never contend on the machine-wide lock."""
    monkeypatch.setenv(DETACHED_LOCK_ANCHOR_ENV, tempfile.mkdtemp(dir=detached_lock_anchors))


@pytest.fixture
def real_detached_lock(monkeypatch):
    """Use the production root anchor; tests that acquire it share the detached-global-lock xdist group."""
    monkeypatch.delenv(DETACHED_LOCK_ANCHOR_ENV)
