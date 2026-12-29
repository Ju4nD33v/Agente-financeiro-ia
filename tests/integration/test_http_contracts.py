"""Security and method matrix, dynamically derived from current OpenAPI.

This complements scenario tests: authentication rejection is not a happy
path. Public endpoints and valid signed webhooks have dedicated tests.
"""
import re

import pytest

from app.main import app

METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
# Invitation acceptance deliberately permits a valid one-time invite without JWT.
OPTIONAL_AUTH = {("post", "/auth/invitations/accept")}
OPERATIONS = [(method, path, spec) for path, ops in app.openapi()["paths"].items()
              for method, spec in ops.items() if method in METHODS]
SECURED = [(method, path) for method, path, spec in OPERATIONS
           if spec.get("security") and (method, path) not in OPTIONAL_AUTH]
PATHS = sorted({path for _, path, _ in OPERATIONS})


def sample_url(path):
    return re.sub(r"\{([^}]+)\}", lambda m: "reconciliation" if m[1] == "report_key" else
                  "00000000-0000-4000-8000-000000000001", path)


@pytest.mark.parametrize("method,path", SECURED, ids=[f"{m.upper()} {p}" for m, p in SECURED])
def test_protected_operation_rejects_missing_and_invalid_bearer(client, method, path):
    url = sample_url(path)
    for headers in ({}, {"Authorization": "Bearer invalid-audit-token"}):
        response = client.request(method.upper(), url, headers=headers, json={})
        assert response.status_code == 401, (method, path, response.status_code, response.text)
        assert response.headers.get("x-content-type-options") == "nosniff"
        assert response.headers.get("x-request-id")


@pytest.mark.parametrize("path", PATHS)
def test_undeclared_http_method_returns_405(client, path):
    response = client.request("TRACE", sample_url(path))
    assert response.status_code == 405, (path, response.status_code)
    assert response.headers.get("allow")
