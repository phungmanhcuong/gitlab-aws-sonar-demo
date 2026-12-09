import os
import subprocess
import sys
import threading

import pytest
from botocore.exceptions import ClientError

from shortlinks.codes import ALPHABET, CODE_LENGTH, is_valid_code, new_code
from shortlinks.config import load_settings
from shortlinks.store import DynamoStore, MemoryStore


def test_codes_are_valid_and_differ() -> None:
    codes = {new_code() for _ in range(500)}
    assert len(codes) == 500
    assert all(len(c) == CODE_LENGTH and set(c) <= set(ALPHABET) for c in codes)
    assert all(is_valid_code(c) for c in codes)
    assert not is_valid_code("abc")
    assert not is_valid_code("abc-def")


def test_memory_store_add_get_hit() -> None:
    store = MemoryStore()
    assert store.add("Abc1234", "https://example.com") is not None
    assert store.add("Abc1234", "https://other.example.com") is None
    assert store.hit("Abc1234").hits == 1  # type: ignore[union-attr]
    assert store.get("Abc1234").hits == 1  # type: ignore[union-attr]
    assert store.get("Zzz9999") is None
    assert store.hit("Zzz9999") is None


def test_dynamo_store_add_get_hit(dynamo_store: DynamoStore) -> None:
    link = dynamo_store.add("Abc1234", "https://example.com")
    assert link is not None and link.hits == 0
    assert dynamo_store.add("Abc1234", "https://other.example.com") is None
    assert dynamo_store.hit("Abc1234").hits == 1  # type: ignore[union-attr]
    assert dynamo_store.hit("Abc1234").hits == 2  # type: ignore[union-attr]
    stored = dynamo_store.get("Abc1234")
    assert stored is not None and stored.url == "https://example.com" and stored.hits == 2


def test_dynamo_store_missing_code(dynamo_store: DynamoStore) -> None:
    assert dynamo_store.get("Zzz9999") is None
    assert dynamo_store.hit("Zzz9999") is None


def test_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_VERSION", "deadbee")
    monkeypatch.setenv("TABLE_NAME", "t")
    settings = load_settings()
    assert settings.is_production
    assert settings.app_version == "deadbee"
    assert settings.table_name == "t"
    monkeypatch.setenv("TABLE_NAME", "")
    assert load_settings().table_name is None


def test_memory_store_counts_every_concurrent_hit() -> None:
    store = MemoryStore()
    threads, hits_each = 8, 500
    start = threading.Barrier(threads)
    added: list[object] = []

    def worker() -> None:
        start.wait()
        added.append(store.add("Abc1234", "https://example.com"))
        for _ in range(hits_each):
            store.hit("Abc1234")

    workers = [threading.Thread(target=worker) for _ in range(threads)]
    for thread in workers:
        thread.start()
    for thread in workers:
        thread.join()

    # One thread created the link, the others saw the code as taken; no hit was lost.
    assert sum(link is not None for link in added) == 1
    assert store.get("Abc1234").hits == threads * hits_each  # type: ignore[union-attr]


def test_dynamo_store_raises_errors_other_than_a_failed_condition(
    dynamo_store: DynamoStore,
) -> None:
    # A missing table is an outage, not "code taken" or "unknown code": never reported as None.
    broken = DynamoStore("table-that-does-not-exist")
    with pytest.raises(ClientError) as add_error:
        broken.add("Abc1234", "https://example.com")
    with pytest.raises(ClientError) as hit_error:
        broken.hit("Abc1234")
    assert add_error.value.response["Error"]["Code"] == "ResourceNotFoundException"
    assert hit_error.value.response["Error"]["Code"] == "ResourceNotFoundException"
    assert dynamo_store.get("Abc1234") is None


def test_importing_the_app_does_not_load_boto3() -> None:
    # A fresh interpreter: this test process has boto3 loaded already (conftest, moto).
    script = (
        "import sys; from shortlinks.main import create_app; create_app(); "
        "print(sorted(m for m in sys.modules if m.split('.')[0] in ('boto3', 'botocore')))"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script],
        env={k: v for k, v in os.environ.items() if k != "TABLE_NAME"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "[]"
