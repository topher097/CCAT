"""LoginRateLimiter unit tests (in-memory login throttle)."""

import time

from ccat.api.auth import LoginRateLimiter


def test_limiter_prunes_expired_entries() -> None:
    """The limiter drops expired keys once its dict grows past 10k."""
    limiter = LoginRateLimiter(limit=5, window_seconds=60)
    now = time.monotonic()
    limiter._hits = {f"old-{index}": (now - 120, 1) for index in range(10_001)}
    assert limiter.check("fresh")
    assert set(limiter._hits) == {"fresh"}
