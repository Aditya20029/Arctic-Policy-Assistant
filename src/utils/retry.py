"""
Rate Limiting + Exponential Backoff with Jitter
Retry decorator and per-minute rate limiter for API calls.
"""

import functools
import logging
import random
import time
from typing import Callable, Tuple, Type

logger = logging.getLogger(__name__)


def retry_with_backoff(
    max_retries: int = 3,
    base_delay: float = 1.0,
    exceptions: Tuple[Type[Exception], ...] = (Exception,),
) -> Callable:
    """
    Decorator: retry a function with exponential backoff + jitter.

    Delay formula: base_delay * (2 ** attempt) + random(0, 0.5)

    Args:
        max_retries: Maximum number of retry attempts.
        base_delay: Base delay in seconds before exponential scaling.
        exceptions: Tuple of exception types that trigger a retry.

    Usage::

        @retry_with_backoff(max_retries=3, base_delay=1.0)
        def call_api():
            ...
    """

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except exceptions as exc:
                    # Never retry quota/429 errors — propagate immediately
                    from pipeline.generation.generate import _QuotaExhaustedError
                    if isinstance(exc, _QuotaExhaustedError):
                        raise
                    last_exception = exc
                    if attempt < max_retries - 1:
                        delay = base_delay * (2 ** attempt) + random.uniform(0, 0.5)
                        logger.warning(
                            "%s attempt %d/%d failed: %s — retrying in %.2fs",
                            func.__name__,
                            attempt + 1,
                            max_retries,
                            exc,
                            delay,
                        )
                        time.sleep(delay)
                    else:
                        logger.error(
                            "%s failed after %d retries: %s",
                            func.__name__,
                            max_retries,
                            exc,
                        )
            raise last_exception  # type: ignore[misc]

        return wrapper

    return decorator


class RateLimiter:
    """
    Tracks calls per minute and sleeps if the rate is exceeded.

    Usage::

        limiter = RateLimiter(max_calls_per_minute=60)
        for item in work:
            limiter.wait()
            do_api_call(item)
    """

    def __init__(self, max_calls_per_minute: int = 60):
        self.max_calls_per_minute = max_calls_per_minute
        self._timestamps: list = []

    def wait(self) -> None:
        """Block until a call is allowed under the per-minute budget."""
        now = time.monotonic()

        # Purge timestamps older than 60 seconds
        cutoff = now - 60.0
        self._timestamps = [t for t in self._timestamps if t > cutoff]

        if len(self._timestamps) >= self.max_calls_per_minute:
            # Sleep until the oldest timestamp falls outside the window
            sleep_for = 60.0 - (now - self._timestamps[0])
            if sleep_for > 0:
                logger.debug("RateLimiter: sleeping %.2fs (budget exhausted)", sleep_for)
                time.sleep(sleep_for)

        self._timestamps.append(time.monotonic())

    @property
    def calls_remaining(self) -> int:
        """How many calls are available in the current 60-second window."""
        now = time.monotonic()
        cutoff = now - 60.0
        recent = sum(1 for t in self._timestamps if t > cutoff)
        return max(0, self.max_calls_per_minute - recent)

    def reset(self) -> None:
        """Clear all tracked timestamps."""
        self._timestamps.clear()
