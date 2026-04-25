"""
Retry Utility — Exponential backoff decorator for async functions.
"""

import asyncio
from functools import wraps
from typing import Tuple, Type
from loguru import logger


def async_retry(
    max_attempts: int = 3,
    base_delay: float = 2.0,
    exceptions: Tuple[Type[Exception], ...] = (Exception,),
):
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return await func(*args, **kwargs)
                except exceptions as exc:
                    last_exc = exc
                    if attempt == max_attempts:
                        logger.error(f"{func.__name__} failed after {max_attempts} attempts: {exc}")
                        raise
                    wait = base_delay * (2 ** (attempt - 1))
                    logger.warning(f"{func.__name__} attempt {attempt}/{max_attempts} failed. Retry in {wait:.1f}s")
                    await asyncio.sleep(wait)
            raise last_exc
        return wrapper
    return decorator
