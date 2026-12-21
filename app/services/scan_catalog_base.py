"""Shared primitives for the dangerous-function and behavioral scan catalogs.

The two scan catalogs (``dangerous_functions_catalog`` and
``behavioral_signatures_catalog``) hold *different* data — their entry
dataclasses have different shapes — so they do not share a common base class.
However, several pieces of logic are genuinely identical across both catalogs
and are consolidated here so there is a single implementation instead of two
diverging copies:

- the ``Severity`` level alias and its numeric sort order,
- the ``get_severity_order`` lookup,
- building the category -> entries index, and
- counting results by severity for a scan report.

Each catalog keeps its own entry dataclass, its own data, and its own
name-specific accessors, and re-exports the shared names so existing import
paths (endpoints and tests) continue to work unchanged.
"""

from collections.abc import Iterable, Sequence
from typing import Any, Final, Literal

# Severity levels, most severe first. Shared by both catalogs.
Severity = Literal["Critical", "High", "Medium", "Low"]

# Canonical severity levels (used to seed per-severity report counters).
_SEVERITY_LEVELS: Final[tuple[str, ...]] = ("Critical", "High", "Medium", "Low")

# Numeric sort order for severity levels (lower = more severe). Allocated once
# at import so the mapping is not rebuilt on every lookup.
_SEVERITY_ORDER: Final[dict[str, int]] = {
    "Critical": 0,
    "High": 1,
    "Medium": 2,
    "Low": 3,
}


def get_severity_order(severity: Severity) -> int:
    """Return numeric sort order for a severity level.

    Lower numbers indicate higher severity.

    Args:
        severity: The severity level string.

    Returns:
        Integer sort order (Critical=0, High=1, Medium=2, Low=3). Unknown
        severities sort last (99).

    """
    return _SEVERITY_ORDER.get(severity, 99)


def build_category_index(entries: Sequence[Any]) -> dict[str, list[Any]]:
    """Build a category -> entries index from a sequence of catalog entries.

    The element type is ``Any`` (rather than a shared base class or Protocol)
    because the two catalogs' entry dataclasses intentionally have different
    shapes and no common base; both expose a ``category`` attribute, which is
    all this helper needs.

    Args:
        entries: The catalog entries to index.

    Returns:
        A dict mapping each category name to the list of entries in it, in
        first-seen order.

    """
    index: dict[str, list[Any]] = {}
    for entry in entries:
        index.setdefault(entry.category, []).append(entry)
    return index


def severity_counts(severities: Iterable[str]) -> dict[str, int]:
    """Count items by severity level for a scan report.

    Args:
        severities: An iterable of severity level strings (e.g. the ``severity``
            attribute of each scan result).

    Returns:
        A dict with one key per canonical severity level, each mapped to the
        number of items at that level. Unknown severities are ignored.

    """
    counts: dict[str, int] = dict.fromkeys(_SEVERITY_LEVELS, 0)
    for severity in severities:
        if severity in counts:
            counts[severity] += 1
    return counts
