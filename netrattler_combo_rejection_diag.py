"""Context-local, fixed-code reasons for ordinary combo evaluation (no tip data)."""
from contextlib import contextmanager
from contextvars import ContextVar

_rejections = ContextVar("ordinary_combo_rejections", default=None)


@contextmanager
def capture_rejections():
    reasons = []
    token = _rejections.set(reasons)
    try:
        yield reasons
    finally:
        _rejections.reset(token)


def reject(code):
    reasons = _rejections.get()
    if reasons is not None:
        reasons.append(code)
    return None
