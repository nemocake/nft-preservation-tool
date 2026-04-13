"""Lightweight timing and counting metrics for the fetch pipeline."""

import time
from collections import defaultdict
from functools import wraps

_timings = defaultdict(list)
_counters = defaultdict(int)


def timed(operation):
    """Decorator that records wall-clock time for a function call."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            start = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                elapsed = time.perf_counter() - start
                _timings[operation].append(elapsed)
        return wrapper
    return decorator


def count(event):
    """Increment a named counter."""
    _counters[event] += 1


def report():
    """Return summary dict of all timings and counters."""
    summary = {}
    for op, times in sorted(_timings.items()):
        summary[op] = {
            'count': len(times),
            'total_s': round(sum(times), 2),
            'avg_s': round(sum(times) / len(times), 3) if times else 0,
            'max_s': round(max(times), 3) if times else 0,
            'min_s': round(min(times), 3) if times else 0,
        }
    summary['counters'] = dict(_counters)
    return summary


def reset():
    """Clear all timings and counters."""
    _timings.clear()
    _counters.clear()
