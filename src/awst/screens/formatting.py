"""Pure formatting helpers for presenting AWS data."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

_MINUTE = 60
_HOUR = 3600
_DAY = 86400
_KIB = 1024
_MASK = "•" * 8


def relative_age(moment: datetime, now: datetime) -> str:
    """Render how long ago ``moment`` was, e.g. "2h ago"."""
    seconds = int((now - moment).total_seconds())
    if seconds < _MINUTE:
        return "just now"
    if seconds < _HOUR:
        return f"{seconds // _MINUTE}m ago"
    if seconds < _DAY:
        return f"{seconds // _HOUR}h ago"
    return f"{seconds // _DAY}d ago"


def seconds_ago(moment: datetime, now: datetime) -> str:
    """Like relative_age, but to the second under a minute, e.g. "7s ago"."""
    seconds = int((now - moment).total_seconds())
    if seconds < _MINUTE:
        return f"{max(seconds, 0)}s ago"
    return relative_age(moment, now)


def mask(value: str, *, revealed: bool) -> str:
    """Hide a value behind a fixed-width mask unless it has been revealed.

    The mask's width is constant so it does not leak the value's length.
    """
    return value if revealed else _MASK


def mask_value(value: str, param_type: str, *, revealed: bool) -> str:
    """Hide a SecureString value behind a fixed-width mask unless it has been revealed; other types show as-is."""
    if param_type == "SecureString":
        return mask(value, revealed=revealed)
    return value


def layer_label(arn: str) -> str:
    """Short "name:version" label for a Lambda layer version ARN; anything unparseable is returned unchanged."""
    parts = arn.split(":")
    if len(parts) < 2:  # noqa: PLR2004 -- name and version are the last two parts
        return arn
    return ":".join(parts[-2:])


def status_style(status: str) -> str:
    """Rich style for a CloudFormation stack status (rollbacks/failures win)."""
    if "ROLLBACK" in status or "FAILED" in status:
        return "red"
    if status.endswith("_IN_PROGRESS"):
        return "yellow"
    if status.endswith("_COMPLETE"):
        return "green"
    return ""


def human_size(size: int) -> str:
    """Render a byte count for humans, e.g. "1.5 KB"."""
    if size < _KIB:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        value /= _KIB
        if round(value, 1) < _KIB or unit == "PB":
            return f"{value:.1f} {unit}"
    return f"{value / _KIB:.1f} PB"


def human_duration(seconds: int) -> str:
    """Render a duration setting in the largest whole unit, e.g. "4 days", "5 min", "90s"."""
    for unit, name in ((_DAY, "day"), (_HOUR, "hour")):
        if seconds >= unit and seconds % unit == 0:
            count = seconds // unit
            return f"{count} {name}" if count == 1 else f"{count} {name}s"
    if seconds >= _MINUTE and seconds % _MINUTE == 0:
        return f"{seconds // _MINUTE} min"
    return f"{seconds}s"


def count_with_delta(current: int, previous: int | None) -> str:
    """Render a count with thousands separators and its change since the previous value, e.g. "12,408 (+312)"."""
    if previous is None or previous == current:
        return f"{current:,}"
    change = current - previous
    sign = "+" if change > 0 else "\u2212"
    return f"{current:,} ({sign}{abs(change):,})"
