import asyncio
import time

import app as app_module


class _QuoteResponse:
    def __init__(self, price=2.5):
        self.price = price

    def raise_for_status(self):
        return None

    def json(self):
        return {"the-open-network": {"usd": self.price}}


def test_gram_usd_quote_is_cached_for_sixty_seconds(monkeypatch):
    calls = {"count": 0}

    class FakeClient:
        def __init__(self, timeout):
            assert timeout == 5.0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *args, **kwargs):
            calls["count"] += 1
            return _QuoteResponse(2.5)

    monkeypatch.setattr(app_module.httpx, "AsyncClient", FakeClient)
    app_module._gram_usd_price_cache.update({"price": 0.0, "fetched_at": 0.0})

    first = asyncio.run(app_module._get_gram_usd_price())
    second = asyncio.run(app_module._get_gram_usd_price())

    assert first == second
    assert first[0] == 2.5
    assert calls["count"] == 1


def test_gram_usd_quote_uses_recent_cache_when_provider_is_temporarily_down(monkeypatch):
    class BrokenClient:
        def __init__(self, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *args, **kwargs):
            raise RuntimeError("provider unavailable")

    monkeypatch.setattr(app_module.httpx, "AsyncClient", BrokenClient)
    fetched_at = int(time.time()) - 120
    app_module._gram_usd_price_cache.update({"price": 2.75, "fetched_at": float(fetched_at)})

    price, quote_time = asyncio.run(app_module._get_gram_usd_price())

    assert price == 2.75
    assert quote_time == fetched_at
