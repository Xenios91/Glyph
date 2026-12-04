"""Tests for the shared scan-catalog primitives in ``scan_catalog_base``.

The dangerous-function and behavioral-scan catalogs share three pieces of
logic that were consolidated into ``app.services.scan_catalog_base``: the
severity sort order, the category index builder, and the per-severity report
counting. They are tested once here instead of duplicated in each scanner's
test file.
"""

from types import SimpleNamespace

from app.services.scan_catalog_base import (
    build_category_index,
    get_severity_order,
    severity_counts,
)


class TestSeverityOrder:
    """Tests for the shared severity sort order."""

    def test_critical_is_first(self) -> None:
        assert get_severity_order("Critical") == 0

    def test_high_is_second(self) -> None:
        assert get_severity_order("High") == 1

    def test_medium_is_third(self) -> None:
        assert get_severity_order("Medium") == 2

    def test_low_is_last(self) -> None:
        assert get_severity_order("Low") == 3

    def test_unknown_severity_sorts_last(self) -> None:
        """An unrecognized severity sorts after all canonical levels."""
        assert get_severity_order("Unknown") == 99

    def test_ordering_allows_sort(self) -> None:
        severities: list[str] = ["Low", "Critical", "Medium", "High"]
        sorted_severities = sorted(severities, key=get_severity_order)
        assert sorted_severities == ["Critical", "High", "Medium", "Low"]


class TestSeverityCounts:
    """Tests for the shared per-severity report counting."""

    def test_empty_iterable_yields_zero_counts(self) -> None:
        counts = severity_counts([])
        assert counts == {"Critical": 0, "High": 0, "Medium": 0, "Low": 0}

    def test_counts_each_severity(self) -> None:
        counts = severity_counts(["Critical", "High", "High", "Low"])
        assert counts == {"Critical": 1, "High": 2, "Medium": 0, "Low": 1}

    def test_unknown_severities_ignored(self) -> None:
        """Unknown severities do not create keys or inflate counts."""
        counts = severity_counts(["Critical", "Unknown", "High"])
        assert set(counts) == {"Critical", "High", "Medium", "Low"}
        assert counts["Critical"] == 1
        assert counts["High"] == 1
        assert counts["Medium"] == 0
        assert counts["Low"] == 0

    def test_counts_sum_to_known_items(self) -> None:
        severities = ["Critical", "High", "High", "Medium", "Low", "Low"]
        counts = severity_counts(severities)
        assert sum(counts.values()) == len(severities)


class TestBuildCategoryIndex:
    """Tests for the shared category -> entries index builder.

    The helper only reads a ``category`` attribute, so lightweight namespace
    objects stand in for the two catalogs' differently-shaped entry
    dataclasses.
    """

    def _entry(self, category: str, name: str = "x") -> SimpleNamespace:
        return SimpleNamespace(category=category, name=name)

    def test_empty_sequence_yields_empty_index(self) -> None:
        assert build_category_index([]) == {}

    def test_groups_entries_by_category(self) -> None:
        entries = [self._entry("A"), self._entry("B"), self._entry("A")]
        index = build_category_index(entries)
        assert set(index) == {"A", "B"}
        assert [e.name for e in index["A"]] == ["x", "x"]
        assert len(index["B"]) == 1

    def test_preserves_first_seen_category_order(self) -> None:
        entries = [self._entry("Second"), self._entry("First"), self._entry("Third")]
        index = build_category_index(entries)
        assert list(index) == ["Second", "First", "Third"]

    def test_preserves_entry_order_within_category(self) -> None:
        entries = [self._entry("A", "a1"), self._entry("B", "b1"), self._entry("A", "a2")]
        index = build_category_index(entries)
        assert [e.name for e in index["A"]] == ["a1", "a2"]
