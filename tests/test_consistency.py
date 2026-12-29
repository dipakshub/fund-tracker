"""Tests for the consistency ranking."""

import unittest
from datetime import date, timedelta

from scripts.update_rankings import (
    SchemeSnapshot,
    _months_before,
    compute_consistency,
    compute_rankings,
    compute_rolling,
)

END = date(2026, 12, 25)


def history(daily: float, days: int = 400) -> list:
    """Daily NAVs compounding at a fixed rate and ending on END."""
    return [
        [(END - timedelta(days=days - i)).isoformat(), 100 * (1 + daily) ** i]
        for i in range(days + 1)
    ]


def fund(code: str) -> SchemeSnapshot:
    snap = SchemeSnapshot.__new__(SchemeSnapshot)
    for key, value in (("scheme_code", code), ("clean_name", f"Fund {code}")):
        object.__setattr__(snap, key, value)
    return snap


def run(cache: dict) -> dict:
    result = compute_consistency([fund(c) for c in cache], cache)
    return {r["scheme_code"]: r for r in result["rows"]}


class TestConsistency(unittest.TestCase):
    def test_scores_and_lowest_first_order(self) -> None:
        cache = {"low": history(0.0001), "high": history(0.001)}
        rows = run(cache)
        self.assertEqual(list(rows), ["high", "low"])
        self.assertEqual((rows["high"]["weekly_score"], rows["high"]["monthly_score"]), (52, 12))
        self.assertEqual((rows["high"]["score"], rows["low"]["score"]), (64, 128))
        self.assertEqual(rows["low"]["avg_weekly_rank"], 2)
        self.assertEqual(rows["low"]["weeks_top10"], 52)

    def test_each_window_is_ranked_separately(self) -> None:
        # "spike" jumps once in the latest week: best in that week and month only
        spike = history(0.0)
        spike[-1][1] = 110
        rows = run({"spike": spike, "steady": history(0.0001)})
        self.assertEqual(rows["spike"]["weekly_score"], 1 + 51 * 2)
        self.assertEqual(rows["spike"]["monthly_score"], 1 + 11 * 2)

    def test_ties_share_rank(self) -> None:
        rows = run({"b": history(0.001), "a": history(0.001), "c": history(0.0)})
        self.assertEqual(list(rows), ["a", "b", "c"])
        self.assertEqual([r["rank"] for r in rows.values()], [1, 1, 3])

    def test_new_and_gappy_funds_do_not_affect_universe(self) -> None:
        gap_start, gap_end = (END - timedelta(days=d) for d in (200, 180))
        gappy = [p for p in history(0.01) if not gap_start.isoformat() < p[0] < gap_end.isoformat()]
        rows = run({"old": history(0.0001), "new": history(0.01, days=100), "gap": gappy})
        self.assertIsNone(rows["new"]["score"])
        self.assertIsNone(rows["gap"]["score"])
        self.assertEqual(rows["old"]["score"], 64)

    def test_short_gap_uses_previous_nav(self) -> None:
        holiday = [p for i, p in enumerate(history(0.001)) if i % 7 != 1]
        self.assertEqual(run({"x": holiday})["x"]["score"], 64)

    def test_weekly_and_monthly_window_boundaries(self) -> None:
        # A 10% step 20 days ago: third weekly window and latest monthly window
        step = history(0.0)
        for point in step[-20:]:
            point[1] = 110
        rows = run({"step": step, "flat": history(0.00001)})
        self.assertEqual(rows["step"]["weekly_score"], 1 + 51 * 2)
        self.assertEqual(rows["step"]["monthly_score"], 1 + 11 * 2)
        self.assertEqual(_months_before(date(2026, 3, 31), 1), date(2026, 2, 28))

    def test_categories_are_ranked_independently(self) -> None:
        schemes, cache = {}, {}
        for order, (code, category, daily) in enumerate(
            [("1", "small-cap", 0.001), ("2", "mid-cap", 0.0001)]
        ):
            snap = fund(code)
            for key, value in (
                ("category_id", category), ("category_name", category), ("group", "Equity"),
                ("category_order", order), ("iso_date", END.isoformat()),
            ):
                object.__setattr__(snap, key, value)
            schemes[code] = snap
            cache[code] = history(daily)
        for category in compute_rankings(schemes, cache, lookback_days=1950)["categories"]:
            self.assertEqual(category["consistency"]["rows"][0]["score"], 64)

    def test_rolling_returns_rank_and_eligibility(self) -> None:
        cache = {"low": history(0.0001, 1500), "high": history(0.001, 1500), "new": history(0.01)}
        result = compute_rolling([fund(c) for c in cache], cache)
        self.assertEqual([r["scheme_code"] for r in result["rows"]], ["high", "low", "new"])
        self.assertIsNone(result["rows"][2]["rank"])
        self.assertEqual(result["rows"][0]["beat_median"], 36)

    def test_return_and_drawdown(self) -> None:
        dip = history(0.0)
        dip[-30][1] = 80
        row = run({"dip": dip})["dip"]
        self.assertEqual((row["return_1y"], row["max_drawdown"]), (0.0, -20.0))


if __name__ == "__main__":
    unittest.main()
