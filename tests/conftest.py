import pytest

from app.rate_limit import limiter


@pytest.fixture(autouse=True)
def _rate_limit_off_by_default():
    """
    Todos os testes compartilham o IP 'testclient'; o limite e desligado
    e so religado nos testes de rate limiting.
    """
    previous = limiter.enabled
    limiter.enabled = False
    limiter.reset()
    yield
    limiter.enabled = previous
    limiter.reset()
