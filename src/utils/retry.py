"""
Rate Limiting + Exponential Backoff
Retry decorator for API calls with configurable backoff.
"""

import logging
import time
import functools
from typing import Callable, Tuple, Type

logger = logging.getLogger(__name__)


def retry(
    max_retries: int = 3,
    backoff_base: float = 1.0,
    backoff_factor: float = 2.0,
    exceptions: Tuple[Type[Exception], ...] = (Exception,),
) -> Callable:
    """
    Decorator: retry a function with exponential backoff.

    Args:
        max_retries: Maximum number of retry attempts.
        backoff_base: Initial wait time in seconds.
        backoff_factor: Multiplier applied to wait time after each retry.
        exceptions: Tuple of exception types to catch and retry.

    Usage:
        @retry(max_retries=3, backoff_base=1.0)
        def call_api():
            ...
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            wait = backoff_base
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    if attempt == max_retries:
                        logger.error(f"{func.__name__} failed after {max_retries} retries: {e}")
                        raise
                    logger.warning(
                        f"{func.__name__} attempt {attempt}/{max_retries} failed: {e} "
                        f"— retrying in {wait:.1f}s"
                    )
                    time.sleep(wait)
                    wait *= backoff_factor
        return wrapper
    return decorator


class RateLimiter:
    """Simple token-bucket rate limiter."""

    def __init__(self, calls_per_second: float = 5.0):
        self.min_interval = 1.0 / calls_per_second
        self._last_call = 0.0

    def wait(self) -> None:
        """Block until the next call is allowed."""
        now = time.monotonic()
        elapsed = now - self._last_call
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last_call = time.monotonic()
