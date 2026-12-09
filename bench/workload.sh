#!/usr/bin/env bash
# Benchmark workload for the shortlinks app. Run from the repository root inside the activated venv:
#
#     time bash bench/workload.sh
#
# What it does (no network, nothing listens on a port, about 10 s):
#   1. cold start, 10 fresh interpreters per store: import shortlinks.main, build the app with
#      create_app() and answer the first GET /health. "memory" is a laptop run (no TABLE_NAME),
#      "dynamo" is the Lambda configuration (TABLE_NAME set; the DynamoDB client is built, never called).
#   2. requests, one interpreter, in-memory store: 2000 x (POST /links, GET /links/{code}, GET /{code}),
#      2000 unknown codes and 2000 GET /health, sent straight to the ASGI app.
# Every phase prints its time; any wrong status code makes the script exit non-zero.
# BENCH_STARTS and BENCH_REQUESTS change the two counts.
set -euo pipefail

cd "$(dirname "$0")/.."

export BENCH_STARTS="${BENCH_STARTS:-10}"
export BENCH_REQUESTS="${BENCH_REQUESTS:-2000}"
# Fake credentials and no metadata lookups: building the DynamoDB client must not reach out anywhere.
export AWS_DEFAULT_REGION=ap-southeast-1 AWS_ACCESS_KEY_ID=bench AWS_SECRET_ACCESS_KEY=bench
export AWS_EC2_METADATA_DISABLED=true
unset TABLE_NAME APP_ENV APP_VERSION

python - <<'PY'
import asyncio
import json
import os
import statistics
import subprocess
import sys
import time

STARTS = int(os.environ["BENCH_STARTS"])
REQUESTS = int(os.environ["BENCH_REQUESTS"])

ASGI = '''
import asyncio


async def call(app, method, path, body=b""):
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8080),
        "headers": [(b"host", b"127.0.0.1:8080"), (b"content-type", b"application/json")],
    }
    reply = {"body": b""}

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            reply["status"] = message["status"]
        else:
            reply["body"] += message.get("body", b"")

    await app(scope, receive, send)
    return reply["status"], reply["body"]
'''

COLD = ASGI + '''
from shortlinks.main import create_app

status, _ = asyncio.run(call(create_app(), "GET", "/health"))
raise SystemExit(0 if status == 200 else 1)
'''


def cold_start(label, env):
    times = []
    for _ in range(STARTS):
        began = time.perf_counter()
        subprocess.run([sys.executable, "-c", COLD], env=env, check=True)
        times.append((time.perf_counter() - began) * 1000)
    print(f"cold start {label:<7} median {statistics.median(times):7.1f} ms   "
          f"min {min(times):7.1f} ms   ({STARTS} fresh interpreters)")


def expect(got, want, what):
    if got != want:
        raise SystemExit(f"{what}: HTTP {got}, expected {want}")


async def requests():
    namespace = {}
    exec(ASGI, namespace)
    call = namespace["call"]
    from shortlinks.main import create_app

    app = create_app()
    phases = {}

    began = time.perf_counter()
    codes = []
    for n in range(REQUESTS):
        body = json.dumps({"url": f"https://example.com/docs/page-{n}?ref=bench"}).encode()
        status, raw = await call(app, "POST", "/links", body)
        expect(status, 201, "POST /links")
        codes.append(json.loads(raw)["code"])
    phases["POST /links"] = time.perf_counter() - began

    for name, path, want in (
        ("GET /{code}", "/{code}", 307),
        ("GET /links/{code}", "/links/{code}", 200),
    ):
        began = time.perf_counter()
        for code in codes:
            status, _ = await call(app, "GET", path.format(code=code))
            expect(status, want, name)
        phases[name] = time.perf_counter() - began

    began = time.perf_counter()
    for n in range(REQUESTS):
        status, _ = await call(app, "GET", f"/zz{n:05d}")
        expect(status, 404, "GET unknown code")
    phases["GET unknown code"] = time.perf_counter() - began

    began = time.perf_counter()
    for _ in range(REQUESTS):
        status, _ = await call(app, "GET", "/health")
        expect(status, 200, "GET /health")
    phases["GET /health"] = time.perf_counter() - began

    for name, seconds in phases.items():
        print(f"{name:<18} {REQUESTS} requests  {seconds:6.2f} s  {seconds / REQUESTS * 1e6:7.0f} us/request")


cold_start("memory", dict(os.environ))
cold_start("dynamo", dict(os.environ, TABLE_NAME="shortlinks-bench-links"))
asyncio.run(requests())
PY
