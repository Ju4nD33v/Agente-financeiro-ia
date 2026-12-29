"""Opt-in pytest plugin: reproducible, privacy-safe HTTP/test execution history.

Run: python -m pytest -p tests.http_audit --http-audit-output /tmp/http-audit.json
Captures only route templates, methods, response status, and pytest IDs; never
request bodies, query strings, tokens, actual resource IDs, or response bodies.
"""
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.routing import compile_path

METHODS = {"get", "post", "patch", "put", "delete", "head", "options", "trace"}
_current = None
_calls = defaultdict(lambda: defaultdict(set))
_outcomes = {}
_cache = {}
_original = None


def pytest_addoption(parser):
    parser.addoption("--http-audit-output", default=None, help="JSON history of HTTP operations and test outcomes")


def _operations(app):
    key = id(app)
    if key not in _cache:
        # FastAPI versions with lazy included routers still expose all ops in
        # OpenAPI; path matching follows definition/insertion order.
        schema = app.openapi() if hasattr(app, "openapi") else {"paths": {}}
        _cache[key] = [(path, compile_path(path)[0], method.upper()) for path, methods in schema["paths"].items()
                       for method in methods if method in METHODS]
    return _cache[key]


def _request(self, method, url, *args, **kwargs):
    response = _original(self, method, url, *args, **kwargs)
    actual = response.request.url.path
    verb = response.request.method.upper()
    ops = _operations(self.app)
    matching = [(path, configured) for path, regex, configured in ops if regex.fullmatch(actual)]
    route = next((path for path, configured in matching if configured == verb), None)
    # Keep all unknown URLs grouped; never persist a real ID or file path.
    if not route:
        route = matching[0][0] if matching else (
            "/app/*" if actual.startswith("/app/") else actual if actual in ("/", "/docs", "/openapi.json", "/redoc", "/health", "/health/ready")
            else "(unlisted path)")
    _calls[f"{verb} {route}"][str(response.status_code)].add(_current or "(outside test)")
    return response


def pytest_configure(config):
    global _original
    if config.getoption("--http-audit-output"):
        _original = TestClient.request
        TestClient.request = _request


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    global _current
    _current = item.nodeid
    yield
    _current = None


def pytest_runtest_logreport(report):
    if report.when == "call" or report.failed or report.skipped:
        old = _outcomes.get(report.nodeid, {})
        # Preserve setup/teardown errors rather than overwriting them.
        outcome = "failed" if report.failed or old.get("outcome") == "failed" else report.outcome
        _outcomes[report.nodeid] = {"outcome": outcome, "phase": report.when,
                                    "duration_seconds": round(report.duration + old.get("duration_seconds", 0), 4)}


def pytest_sessionfinish(session, exitstatus):
    global _original
    path = session.config.getoption("--http-audit-output")
    if not path:
        return
    try:
        from app.main import app
        inventory = sorted({f"{method} {route}" for route, _, method in _operations(app)})
        result = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "exit_status": int(exitstatus),
            "inventory": inventory,
            "operations": {key: {status: sorted(ids) for status, ids in sorted(statuses.items())}
                           for key, statuses in sorted(_calls.items())},
            "tests": {key: value for key, value in sorted(_outcomes.items())},
        }
        output = Path(path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    finally:
        if _original:
            TestClient.request = _original
