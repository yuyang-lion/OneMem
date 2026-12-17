"""Monotonic request deadlines shared by all remote verification stages."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import math
import time
from typing import Iterator, Optional


DEFAULT_REQUEST_DEADLINE_SECONDS = 1.5
_REQUEST_DEADLINE: ContextVar[Optional[float]] = ContextVar(
    "onemem_request_deadline",
    default=None,
)


def _checked_absolute(value: float, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError("%s must be a finite monotonic timestamp" % name)
    return float(value)


def current_request_deadline() -> Optional[float]:
    return _REQUEST_DEADLINE.get()


def effective_deadline(
    *,
    deadline: Optional[float] = None,
    started: Optional[float] = None,
    seconds: Optional[float] = None,
) -> Optional[float]:
    """Return the earliest explicit, relative and active request deadline."""

    candidates = []
    if deadline is not None:
        candidates.append(_checked_absolute(deadline, "deadline"))
    if seconds is not None:
        if (
            isinstance(seconds, bool)
            or not isinstance(seconds, (int, float))
            or not math.isfinite(seconds)
            or seconds <= 0
        ):
            raise ValueError("seconds must be positive")
        base = time.monotonic() if started is None else _checked_absolute(started, "started")
        candidates.append(base + float(seconds))
    active = current_request_deadline()
    if active is not None:
        candidates.append(active)
    return min(candidates) if candidates else None


@contextmanager
def request_deadline(
    *,
    seconds: Optional[float] = None,
    deadline: Optional[float] = None,
) -> Iterator[Optional[float]]:
    """Install one absolute monotonic deadline for a restricted request."""

    effective = effective_deadline(deadline=deadline, seconds=seconds)
    if effective is None:
        raise ValueError("request deadline requires seconds or an absolute timestamp")
    token = _REQUEST_DEADLINE.set(effective)
    try:
        yield effective
    finally:
        _REQUEST_DEADLINE.reset(token)

