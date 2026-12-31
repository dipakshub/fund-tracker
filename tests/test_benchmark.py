"""Tests for benchmark selection and rebasing."""

import unittest

from scripts.update_rankings import benchmark_series


class TestBenchmarkSeries(unittest.TestCase):
    def test_rebased_on_chart_dates(self) -> None:
        history = [["2026-01-02", 50.0], ["2026-01-05", 55.0]]
        chart = [["2026-01-02", 100], ["2026-01-04", 100], ["2026-01-05", 100]]
        self.assertEqual(benchmark_series(history, chart), [100.0, 100.0, 110.0])

    def test_short_history_gives_no_series(self) -> None:
        chart = [["2025-01-01", 100], ["2026-01-05", 100]]
        self.assertEqual(benchmark_series([["2026-01-02", 50.0]], chart), [])


if __name__ == "__main__":
    unittest.main()
