import pytest
import uvicorn
from conftest import TABLE
from fastapi import FastAPI
from fastapi.testclient import TestClient

import shortlinks.main as main
from shortlinks.config import Settings
from shortlinks.main import create_app
from shortlinks.store import DynamoStore, MemoryStore


def test_health_reports_env_and_version(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "env": "test", "version": "abc1234"}


def test_create_follow_and_count(client: TestClient) -> None:
    created = client.post("/links", json={"url": "https://docs.gitlab.com/ci/"})
    assert created.status_code == 201
    body = created.json()
    assert len(body["code"]) == 7
    assert body["short_url"].endswith("/" + body["code"])
    assert body["hits"] == 0

    followed = client.get("/" + body["code"])
    assert followed.status_code == 307
    assert followed.headers["location"] == "https://docs.gitlab.com/ci/"

    stats = client.get("/links/" + body["code"])
    assert stats.status_code == 200
    assert stats.json()["hits"] == 1


def test_rejects_urls_that_are_not_http(client: TestClient) -> None:
    for url in ["javascript:alert(1)", "ftp://example.com/file", "not a url", ""]:
        assert client.post("/links", json={"url": url}).status_code == 422


def test_rejects_very_long_urls(client: TestClient) -> None:
    url = "https://example.com/" + "a" * 2100
    assert client.post("/links", json={"url": url}).status_code == 422


def test_unknown_and_malformed_codes_are_404(client: TestClient) -> None:
    for path in ["/AAAAAAA", "/links/AAAAAAA", "/bad", "/links/bad!code", "/links"]:
        assert client.get(path).status_code == 404, path


def test_gives_up_when_every_code_is_taken(settings: Settings) -> None:
    class FullStore(MemoryStore):
        def add(self, code: str, url: str) -> None:
            return None

    client = TestClient(create_app(settings, FullStore()))
    assert client.post("/links", json={"url": "https://example.com"}).status_code == 503


def test_docs_only_outside_production() -> None:
    staging = TestClient(create_app(Settings("staging", "v", None), MemoryStore()))
    production = TestClient(create_app(Settings("production", "v", None), MemoryStore()))
    assert staging.get("/openapi.json").status_code == 200
    assert production.get("/openapi.json").status_code == 404
    assert production.get("/docs").status_code == 404


def test_create_link_retries_when_the_generated_code_is_taken(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes = iter(["Taken01", "Taken01", "Taken01", "Free002"])
    monkeypatch.setattr("shortlinks.main.new_code", lambda: next(codes))

    first = client.post("/links", json={"url": "https://example.com/first"})
    second = client.post("/links", json={"url": "https://example.com/second"})

    assert first.json()["code"] == "Taken01"
    assert second.status_code == 201
    assert second.json()["code"] == "Free002"
    # The collision did not overwrite the link that already owned the code.
    assert client.get("/links/Taken01").json()["url"] == "https://example.com/first"
    assert client.get("/links/Free002").json()["url"] == "https://example.com/second"


def test_create_app_stores_links_in_dynamo_only_when_a_table_is_configured(
    dynamo_store: DynamoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TABLE_NAME", TABLE)
    with_table = TestClient(create_app())
    created = with_table.post("/links", json={"url": "https://example.com/dynamo"})
    in_table = created.json()["code"]
    stored = dynamo_store.get(in_table)
    assert stored is not None and stored.url == "https://example.com/dynamo"

    monkeypatch.setenv("TABLE_NAME", "")
    without_table = TestClient(create_app())
    created = without_table.post("/links", json={"url": "https://example.com/memory"})
    in_memory = created.json()["code"]
    assert without_table.get("/links/" + in_memory).status_code == 200
    assert dynamo_store.get(in_memory) is None


def test_importing_main_builds_no_app_until_it_is_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delitem(vars(main), "app", raising=False)
    built: list[FastAPI] = []

    def counting_create_app() -> FastAPI:
        built.append(create_app(Settings("test", "v", None), MemoryStore()))
        return built[-1]

    monkeypatch.setattr(main, "create_app", counting_create_app)
    assert built == []

    # The old entry point `shortlinks.main:app` still resolves, to one app built on first use.
    assert main.app is built[0]
    assert main.app is built[0]
    assert len(built) == 1
    with pytest.raises(AttributeError, match="no_such_name"):
        _ = main.no_such_name


def test_uvicorn_loads_the_factory_entry_point_of_the_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TABLE_NAME", raising=False)
    monkeypatch.setenv("APP_VERSION", "abc1234")
    config = uvicorn.Config("shortlinks.main:create_app", factory=True)
    config.load()
    health = TestClient(config.loaded_app).get("/health")
    assert health.json()["version"] == "abc1234"
