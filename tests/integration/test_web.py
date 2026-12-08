"""Interface web estatica servida pela API."""


def test_root_redirects_to_app(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 307 and response.headers["location"] == "/app/"


def test_app_is_served_with_strict_csp(client):
    page = client.get("/app/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert '<script src="/app/app.js"' in page.text
    csp = page.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp

    script = client.get("/app/app.js")
    assert script.status_code == 200 and "javascript" in script.headers["content-type"]
    # A interface nunca injeta HTML vindo da API.
    assert "innerHTML" not in script.text


def test_api_keeps_restrictive_csp(client):
    assert client.get("/health").headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
