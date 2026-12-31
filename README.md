# Indian Mutual Fund Performance Tracker

Zero-cost, database-free static web application that tracks and ranks the Top 10 performing **Direct Plan – Growth** Indian mutual funds across SEBI categories and trailing trading-day horizons (`1W`, `1M`, `1Q`, `1Y`).

## Architecture

- **Data Ingestion & Ranking (`scripts/update_rankings.py`)**:
  - Fetches daily closing NAVs from AMFI `NAVAll.txt`.
  - Filters strictly to open-ended `Direct Plan – Growth` schemes (excluding Regular, IDCW/Dividend, Bonus, Segregated, and Institutional variants).
  - Backfills new schemes (and runs weekly Sunday self-healing syncs) from `api.mfapi.in`.
  - Stores a gzipped 265-trading-day rolling cache in `docs/data/history_cache.json.gz`.
  - Computes Top 10 simple point-to-point returns across `5`, `21`, `63`, and `252` trading days, with CAGR for horizons beyond 1 year, excluding schemes lagging their category's newest NAV date by more than 10 calendar days.
- **Automation (`.github/workflows/nightly-update.yml`)**:
  - `0 18 * * 1-5` (11:30 PM IST, Mon–Fri) — same-night NAV update.
  - `0 2 * * 2-6` (7:30 AM IST, Tue–Sat) — morning catch-up for late-reporting AMCs.
  - `0 3 * * 0` (8:30 AM IST, Sun) — weekly self-healing historical sync.
  - `workflow_dispatch` — manual trigger with `force_full_sync` and `lookback_days` inputs.
- **Frontend (`docs/index.html`, `docs/styles.css`, `docs/app.js`)**:
  - Static responsive HTML/CSS/JS reading `docs/data/rankings.json` directly, defaulting to **Small Cap** and **1W**.

## Consistency Ranking

`Score = sum of 52 weekly category ranks + sum of 12 monthly category ranks`; lower is better. Rank 1 is the highest return, and equal returns (or scores) share a rank (1, 1, 3).

- **Dates:** windows end on the latest date every fresh fund in the category has reported. Weekly windows step back 7 days; monthly windows step back calendar months.
- **NAV selection:** last NAV on or before each date, at most 7 days old. No later NAV is ever used.
- **Eligibility:** all 64 windows must be computable. Other funds show "Insufficient History" and are excluded from every rank, so the universe is fixed.
- **Limitations:** only currently active funds in their current category are evaluated (survivorship bias). Past consistency does not predict returns.

## CAGR / Rolling modes

CAGR mode: simple return up to 1 year, CAGR beyond. Rolling mode: average of back-to-back weekly returns over 1, 4, 12, 52, 156 or 260 weeks (1W equals the simple return). Funds missing any week are left out.

## Benchmarks

The chart can show each category's benchmark instead of the Top 10 average. An index fund stands in for the Total Return Index, so it trails the TRI by its costs and tracking error: Axis Nifty 100 (Large Cap), Motilal Oswal Nifty Midcap 150 (Mid Cap) and Motilal Oswal Nifty Smallcap 250 (Small Cap).

## Setup & Deployment

1. Push this repository to a **public** GitHub repository.
2. In **Settings → Pages**, set Source to **Deploy from a branch**, branch `main`, folder `/docs`.
3. Trigger **Actions → Nightly Mutual Fund Rankings Update → Run workflow**:
   - **Phase 1 (MVP Validation)**: Set `lookback_days` to `14` and `force_full_sync` to `true` to verify the pipeline and GitHub Pages rendering.
   - **Phase 2 (Full Scale)**: Run with `lookback_days` = `400` and `force_full_sync` = `true`.

## Local Development & Tests

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python scripts/update_rankings.py --lookback-days 400 --force-full-sync
python -m http.server --directory docs 8080
```
