"""Unit tests for scripts/update_rankings.py."""

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from scripts.update_rankings import (
    MAX_HISTORY_ENTRIES,
    clean_fund_name,
    compute_rankings,
    is_eligible_direct_growth,
    load_history_cache,
    merge_history_entries,
    parse_amfi_nav_text,
    save_json_atomic,
)


class TestFilteringAndCleaning(unittest.TestCase):
    def test_eligible_direct_growth(self) -> None:
        self.assertTrue(is_eligible_direct_growth("Quant Small Cap Fund - Direct Plan - Growth"))
        self.assertTrue(
            is_eligible_direct_growth("Nippon India Small Cap Fund - Direct Plan Growth Plan - Growth Option")
        )
        self.assertTrue(is_eligible_direct_growth("DSP Small Cap Fund - Direct - Growth"))
        self.assertTrue(
            is_eligible_direct_growth("HDFC Dividend Yield Fund - Direct Plan - Growth Option")
        )

        # Exclusions
        self.assertFalse(is_eligible_direct_growth("Quant Small Cap Fund - Regular Plan - Growth"))
        self.assertFalse(is_eligible_direct_growth("Quant Small Cap Fund - Direct Plan - IDCW"))
        self.assertFalse(is_eligible_direct_growth("Quant Small Cap Fund - Direct Plan - Dividend Payout"))
        self.assertFalse(is_eligible_direct_growth("Quant Small Cap Fund - Direct Plan - Bonus"))
        self.assertFalse(
            is_eligible_direct_growth("Franklin India Credit Risk Fund - Direct - Growth (Segregated Portfolio 1)")
        )
        self.assertFalse(is_eligible_direct_growth("SBI Liquid Fund - Direct Plan - Institutional - Growth"))
        self.assertFalse(is_eligible_direct_growth("UTI Nifty 50 ETF"))

    def test_clean_fund_name(self) -> None:
        cases = [
            ("Quant Small Cap Fund - Direct Plan - Growth", "Quant Small Cap Fund"),
            (
                "Nippon India Small Cap Fund - Direct Plan Growth Plan - Growth Option",
                "Nippon India Small Cap Fund",
            ),
            (
                "Aditya Birla Sun Life Frontline Equity Fund - Growth - Direct Plan",
                "Aditya Birla Sun Life Frontline Equity Fund",
            ),
            ("DSP Small Cap Fund - Direct - Growth", "DSP Small Cap Fund"),
            ("HSBC Small Cap Fund-Direct Growth", "HSBC Small Cap Fund"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_fund_name(raw), expected)


class TestAmfiParser(unittest.TestCase):
    def test_parse_amfi_nav_text(self) -> None:
        sample = """Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date
Open Ended Schemes(Equity Scheme - Small Cap Fund)
Quant Mutual Fund
120828;INF966L01689;-;Quant Small Cap Fund - Direct Plan - Growth;250.5000;11-Dec-2026
120827;INF966L01671;-;Quant Small Cap Fund - Regular Plan - Growth;230.1000;11-Dec-2026
120829;INF966L01697;-;Quant Small Cap Fund - Direct Plan - IDCW;45.2000;11-Dec-2026
120830;INF966L01705;-;Broken NAV Fund - Direct Plan - Growth;N.A.;11-Dec-2026
Open Ended Schemes(Equity Scheme - Dividend Yield Fund)
148556;INF179KC1965;-;HDFC Dividend Yield Fund - Direct Plan - Growth Option;24.1234;11-Dec-2026
Close Ended Schemes(Equity Scheme - ELSS)
111111;INF000000001;-;Closed Tax Saver - Direct Plan - Growth;15.0000;11-Dec-2026
"""
        # Default filter tracks only Large, Mid, and Small Cap
        parsed_default = parse_amfi_nav_text(sample)
        self.assertEqual(set(parsed_default.keys()), {"120828"})
        self.assertEqual(parsed_default["120828"].category_id, "small-cap")
        self.assertEqual(parsed_default["120828"].group, "Equity")
        self.assertEqual(parsed_default["120828"].iso_date, "2026-12-11")

        # Full mode (enabled_categories=None) includes all categories
        parsed_all = parse_amfi_nav_text(sample, enabled_categories=None)
        self.assertEqual(set(parsed_all.keys()), {"120828", "148556"})
        self.assertEqual(parsed_all["148556"].category_id, "dividend-yield")

    def test_parse_amfi_eight_column_format(self) -> None:
        sample = """Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date
Open Ended Schemes(Children’s Fund - Childrens' Fund)
Axis Mutual Fund
135762;INF846K01WO1;-;Axis Children's Fund;Direct Plan;Growth Option;31.9065;11-Dec-2026
135765;INF846K01WP8;-;Axis Children's Fund;Direct Plan;IDCW Option;29.3917;11-Dec-2026
135759;INF846K01WJ1;-;Axis Children's Fund;Regular Plan;Growth Option;27.7265;11-Dec-2026
Open Ended Schemes(Equity Schemes - Small Cap Fund)
125497;INF123456789;-;SBI Small Cap Fund;Direct Plan;Growth;182.45;11-Dec-2026
"""
        parsed = parse_amfi_nav_text(sample, enabled_categories=None)
        self.assertEqual(set(parsed.keys()), {"135762", "125497"})
        self.assertEqual(parsed["135762"].category_id, "childrens")
        self.assertEqual(parsed["135762"].clean_name, "Axis Children's Fund")
        self.assertEqual(parsed["125497"].category_id, "small-cap")
        self.assertEqual(parsed["125497"].nav, 182.45)


class TestHistoryAndRankings(unittest.TestCase):
    def test_merge_history_entries_dedup_sort_cap(self) -> None:
        existing = [[f"2025-01-{i:02d}", float(i)] for i in range(1, 20)]
        incoming = [("2025-01-10", 99.5), ("2025-01-25", 105.0)]
        merged = merge_history_entries(existing, incoming, max_entries=10)
        self.assertEqual(len(merged), 10)
        self.assertEqual(merged[-1], ["2025-01-25", 105.0])
        self.assertEqual(merged[0][0], "2025-01-11")

        # Verify default cap constant is 1320 (supports up to 5Y = 1260 trading days)
        self.assertEqual(MAX_HISTORY_ENTRIES, 1320)

    def test_compute_rankings_windows_and_staleness(self) -> None:
        # Build 12 schemes in Small Cap to verify Top 10 cap, newer fund eligibility, and staleness
        lines = [
            "Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date",
            "Open Ended Schemes(Equity Scheme - Small Cap Fund)",
        ]
        cache = {}
        base_dt = date(2026, 1, 1)

        for idx in range(1, 13):
            code = str(100000 + idx)
            # 11th scheme is stale (15 days behind)
            if idx == 11:
                latest_str = "26-Nov-2026"
                lines.append(f"{code};INF;-;Stale Fund {idx} - Direct Plan - Growth;100.0;26-Nov-2026")
                cache[code] = [[(base_dt + timedelta(days=d)).isoformat(), 100.0] for d in range(260)]
                cache[code][-1] = ["2026-11-26", 500.0]
                continue

            # 12th scheme is a new fund with only 10 trading days (eligible for 1W, not 1M/1Q/1Y)
            if idx == 12:
                lines.append(f"{code};INF;-;Newcomer Fund {idx} - Direct Plan - Growth;120.0;11-Dec-2026")
                cache[code] = [
                    [(date(2026, 12, 1) + timedelta(days=d)).isoformat(), 100.0 + d * 2]
                    for d in range(10)
                ]
                cache[code][-1] = ["2026-12-11", 120.0]
                continue

            # Schemes 1..10 have full 255 trading days; higher idx has higher return
            nav_latest = 100.0 + idx * 10.0
            lines.append(f"{code};INF;-;Alpha Fund {idx:02d} - Direct Plan - Growth;{nav_latest};11-Dec-2026")
            history = []
            for d in range(254):
                history.append([(base_dt + timedelta(days=d)).isoformat(), 100.0])
            history.append(["2026-12-11", nav_latest])
            cache[code] = history

        schemes = parse_amfi_nav_text("\n".join(lines))
        fund_meta = {
            "100001": {"expense_ratio": 0.45, "aum_cr": 500.0},
            "100010": {"expense_ratio": 0.90, "aum_cr": 20000.0},
            # Newcomer (rank #11 in 1W) has extreme low/high values -> must be included in category ranges!
            "100012": {"expense_ratio": 0.25, "aum_cr": 45000.0},
        }
        rankings = compute_rankings(schemes, cache, lookback_days=1850, fund_meta=fund_meta)

        self.assertEqual(rankings["metadata"]["total_categories"], 1)
        horizon_keys = [h["key"] for h in rankings["metadata"]["horizons"]]
        self.assertEqual(horizon_keys, ["1W", "1M", "1Q", "1Y", "3Y", "5Y"])

        small_cap = rankings["categories"][0]
        self.assertEqual(small_cap["id"], "small-cap")
        # Stale fund excluded -> 11 fresh schemes
        self.assertEqual(small_cap["eligible_schemes"], 11)
        # 1W has all 11 eligible schemes returned (pagination/search can see ranks #11+)
        self.assertEqual(small_cap["counts"]["1W"], 11)
        self.assertEqual(len(small_cap["rankings"]["1W"]), 11)
        # Category ranges consider ALL fresh schemes (including rank #11)
        self.assertEqual(small_cap["ranges"]["expense_ratio"], {"min": 0.25, "max": 0.90})
        self.assertEqual(small_cap["ranges"]["aum_cr"], {"min": 500.0, "max": 45000.0})
        # 1Y has only 10 eligible (newcomer excluded)
        self.assertEqual(small_cap["counts"]["1Y"], 10)
        self.assertEqual(small_cap["rankings"]["1Y"][0]["name"], "Alpha Fund 10")
        self.assertEqual(small_cap["rankings"]["1Y"][0]["return_pct"], 100.0)
        self.assertEqual(small_cap["rankings"]["1Y"][0]["rank"], 1)

        # Verify Top-10 average index chart series (Base 100) and per-fund series
        chart_1y = small_cap["charts"]["1Y"]
        self.assertEqual(len(chart_1y), 253)
        self.assertEqual(chart_1y[0][1], 100.0)
        # Alpha Fund 1..10 have returns 10%, 20%, ..., 100% -> average 55% -> index 155.0
        self.assertEqual(chart_1y[-1][1], 155.0)
        top_fund_series = small_cap["rankings"]["1Y"][0]["series"]
        self.assertEqual(len(top_fund_series), 253)
        self.assertEqual(top_fund_series[0], 100.0)
        self.assertEqual(top_fund_series[-1], 200.0)

    def test_gzip_cache_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "history_cache.json.gz"
            payload = {"120828": [["2026-12-10", 249.1], ["2026-12-11", 250.5]]}
            save_json_atomic(path, payload, gzipped=True)
            loaded = load_history_cache(path)
            self.assertEqual(loaded, payload)


if __name__ == "__main__":
    unittest.main()
