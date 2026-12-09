"""scripts/smoke.py against the real API served on a local port (no deployed environment needed)."""

import runpy
import socket
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn

from shortlinks.config import Settings
from shortlinks.main import create_app
from shortlinks.store import LinkStore, MemoryStore

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "smoke.py"
VERSION = "abc1234"


class FullStore(MemoryStore):
    """A store with no free code left: POST /links answers 503."""

    def add(self, code: str, url: str) -> None:
        return None


@contextmanager
def serve(store: LinkStore) -> Iterator[str]:
    app = create_app(Settings(app_env="test", app_version=VERSION, table_name=None), store)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


def run_smoke(monkeypatch: pytest.MonkeyPatch, *argv: str) -> object:
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), *argv])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    return exit_info.value.code


def test_passes_against_a_healthy_service(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = MemoryStore()
    with serve(store) as base_url:
        # A trailing slash on the base URL must not break the request paths.
        code = run_smoke(monkeypatch, base_url + "/", "--version", VERSION)

    out = capsys.readouterr().out
    assert code == 0
    assert out.count("PASS  ") == 6 and "FAIL" not in out
    # The redirect was checked, not followed: exactly one visit was counted.
    assert "PASS  redirect: 307 -> https://docs.gitlab.com/ci/" in out
    assert "PASS  stats count the visit: 200 hits=1" in out
    assert "PASS  unknown code is 404: 404" in out
    assert "PASS  non-http URL is 422: 422" in out
    assert "smoke: passed (0 failure(s))" in out


def test_fails_when_the_service_reports_another_version(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with serve(MemoryStore()) as base_url:
        code = run_smoke(monkeypatch, base_url, "--version", "0ldc0de")

    out = capsys.readouterr().out
    assert code == 1
    assert f"FAIL  health: 200 version={VERSION}" in out
    assert "smoke: FAILED (1 failure(s))" in out


def test_fails_when_links_cannot_be_created(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with serve(FullStore()) as base_url:
        code = run_smoke(monkeypatch, base_url, "--version", VERSION)

    out = capsys.readouterr().out
    assert code == 1
    assert "PASS  health" in out
    assert "FAIL  create link: 503 code=" in out
    assert "FAIL  redirect: 404 -> None" in out
    assert "FAIL  stats count the visit: 307 hits=None" in out
    assert "smoke: FAILED (3 failure(s))" in out


def test_version_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    assert run_smoke(monkeypatch, "http://127.0.0.1:1") == 2
