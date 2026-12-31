#!/usr/bin/env python3
"""Async AMFI + MFapi.in ingestion, incremental caching, and ranking engine.

Produces:
  - docs/data/history_cache.json.gz (gzipped {scheme_code: [[iso_date, nav], ...]})
  - docs/data/rankings.json (precomputed Top 10 leaderboards by SEBI category & horizon)
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import logging
import os
import re
from dataclasses import dataclass
from functools import partial
from bisect import bisect_right
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import aiohttp

AMFI_NAV_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
MFAPI_SCHEME_URL = "https://api.mfapi.in/mf/{scheme_code}"
KUVERA_ISIN_URL = "https://mf.captnemo.in/kuvera/{isin}"

IST = timezone(timedelta(hours=5, minutes=30))

MAX_HISTORY_ENTRIES = 1320
STALE_DAYS_THRESHOLD = 10
TOP_N = 10
MAX_NAV_GAP_DAYS = 7
# Index funds used as proxies for each category's Total Return Index
BENCHMARK_FUNDS = {
    "large-cap": "axis nifty 100 index fund",
    "mid-cap": "motilal oswal nifty midcap 150 index fund",
    "small-cap": "motilal oswal nifty smallcap 250 index fund",
}
ROLLING_WEEKS = {"1W": 1, "1M": 4, "1Q": 12, "1Y": 52, "3Y": 156, "5Y": 260}
DEFAULT_LOOKBACK_DAYS = 1950
DEFAULT_CONCURRENCY = 16
DEFAULT_ENABLED_CATEGORIES: frozenset[str] = frozenset({"large-cap", "mid-cap", "small-cap"})

HORIZONS: list[tuple[str, str, int]] = [
    ("1W", "1 Week", 5),
    ("1M", "1 Month", 21),
    ("1Q", "1 Quarter", 63),
    ("1Y", "1 Year", 252),
    ("3Y", "3 Years", 756),
    ("5Y", "5 Years", 1260),
]

GROUP_ORDER = ["Equity", "Hybrid", "Debt", "Index & Solution"]

# Canonical mapping from normalized AMFI Open Ended Schemes(...) header
# to (group, category_id, display_name, sort_order).
CATEGORY_DEFINITIONS: list[tuple[str, str, str, list[str]]] = [
    # Equity (11)
    (
        "Equity",
        "large-cap",
        "Large Cap",
        ["equity scheme - large cap fund", "equity schemes - large cap fund"],
    ),
    (
        "Equity",
        "large-mid-cap",
        "Large & Mid Cap",
        ["equity scheme - large & mid cap fund", "equity schemes - large & mid cap fund"],
    ),
    (
        "Equity",
        "mid-cap",
        "Mid Cap",
        ["equity scheme - mid cap fund", "equity schemes - mid cap fund"],
    ),
    (
        "Equity",
        "small-cap",
        "Small Cap",
        ["equity scheme - small cap fund", "equity schemes - small cap fund"],
    ),
    (
        "Equity",
        "flexi-cap",
        "Flexi Cap",
        ["equity scheme - flexi cap fund", "equity schemes - flexi cap fund"],
    ),
    (
        "Equity",
        "multi-cap",
        "Multi Cap",
        ["equity scheme - multi cap fund", "equity schemes - multi cap fund"],
    ),
    (
        "Equity",
        "focused",
        "Focused",
        ["equity scheme - focused fund", "equity schemes - focused fund"],
    ),
    (
        "Equity",
        "value-contra",
        "Value & Contra",
        [
            "equity scheme - value fund",
            "equity schemes - value fund",
            "equity scheme - contra fund",
            "equity schemes - contra fund",
        ],
    ),
    (
        "Equity",
        "dividend-yield",
        "Dividend Yield",
        ["equity scheme - dividend yield fund", "equity schemes - dividend yield fund"],
    ),
    (
        "Equity",
        "sectoral-thematic",
        "Sectoral / Thematic",
        [
            "equity scheme - sectoral/ thematic",
            "equity scheme - sectoral / thematic",
            "equity schemes - sectoral fund",
            "equity schemes - thematic fund",
        ],
    ),
    (
        "Equity",
        "elss",
        "ELSS (Tax Saver)",
        ["equity scheme - elss", "equity schemes - elss- tax saver fund"],
    ),
    # Hybrid (6)
    (
        "Hybrid",
        "aggressive-hybrid",
        "Aggressive & Balanced Hybrid",
        [
            "hybrid scheme - aggressive hybrid fund",
            "hybrid schemes - aggressive hybrid fund",
            "hybrid scheme - balanced hybrid fund",
            "hybrid schemes - balanced hybrid fund",
        ],
    ),
    (
        "Hybrid",
        "conservative-hybrid",
        "Conservative Hybrid",
        [
            "hybrid scheme - conservative hybrid fund",
            "hybrid schemes - conservative hybrid fund",
        ],
    ),
    (
        "Hybrid",
        "balanced-advantage",
        "Balanced Advantage",
        [
            "hybrid scheme - dynamic asset allocation or balanced advantage",
            "hybrid schemes - balanced advantage fund/ dynamic asset allocation",
        ],
    ),
    (
        "Hybrid",
        "multi-asset",
        "Multi Asset Allocation",
        [
            "hybrid scheme - multi asset allocation",
            "hybrid schemes - multi asset allocation fund",
        ],
    ),
    (
        "Hybrid",
        "arbitrage",
        "Arbitrage",
        ["hybrid scheme - arbitrage fund", "hybrid schemes - arbitrage fund"],
    ),
    (
        "Hybrid",
        "equity-savings",
        "Equity Savings",
        ["hybrid scheme - equity savings", "hybrid schemes - equity savings fund"],
    ),
    # Debt (16)
    (
        "Debt",
        "overnight",
        "Overnight",
        ["debt scheme - overnight fund", "income/debt oriented schemes - overnight fund"],
    ),
    (
        "Debt",
        "liquid",
        "Liquid",
        ["debt scheme - liquid fund", "income/debt oriented schemes - liquid fund"],
    ),
    (
        "Debt",
        "ultra-short-duration",
        "Ultra Short Duration",
        [
            "debt scheme - ultra short duration fund",
            "income/debt oriented schemes - ultra short term fund",
            "income/debt oriented schemes - ultra short to short term fund",
        ],
    ),
    ("Debt", "low-duration", "Low Duration", ["debt scheme - low duration fund"]),
    (
        "Debt",
        "money-market",
        "Money Market",
        ["debt scheme - money market fund", "income/debt oriented schemes - money market fund"],
    ),
    (
        "Debt",
        "short-duration",
        "Short Duration",
        ["debt scheme - short duration fund", "income/debt oriented schemes - short term fund"],
    ),
    (
        "Debt",
        "medium-duration",
        "Medium Duration",
        ["debt scheme - medium duration fund", "income/debt oriented schemes - medium term fund"],
    ),
    (
        "Debt",
        "medium-to-long-duration",
        "Medium to Long Duration",
        [
            "debt scheme - medium to long duration fund",
            "income/debt oriented schemes - medium to long term fund",
        ],
    ),
    (
        "Debt",
        "long-duration",
        "Long Duration",
        ["debt scheme - long duration fund", "income/debt oriented schemes - long term fund"],
    ),
    (
        "Debt",
        "dynamic-bond",
        "Dynamic Bond",
        ["debt scheme - dynamic bond", "income/debt oriented schemes - dynamic term fund"],
    ),
    (
        "Debt",
        "corporate-bond",
        "Corporate Bond",
        ["debt scheme - corporate bond fund", "income/debt oriented schemes - corporate bond fund"],
    ),
    (
        "Debt",
        "credit-risk",
        "Credit Risk",
        ["debt scheme - credit risk fund", "income/debt oriented schemes - credit risk fund"],
    ),
    (
        "Debt",
        "banking-psu",
        "Banking & PSU",
        [
            "debt scheme - banking and psu fund",
            "income/debt oriented schemes - banking and psu debt fund",
        ],
    ),
    (
        "Debt",
        "gilt",
        "Gilt",
        ["debt scheme - gilt fund", "income/debt oriented schemes - gilt fund"],
    ),
    (
        "Debt",
        "gilt-10y",
        "Gilt (10Y Constant)",
        [
            "debt scheme - gilt fund with 10 year constant duration",
            "income/debt oriented schemes - 10-year constant maturity gilt fund",
        ],
    ),
    (
        "Debt",
        "floater",
        "Floater",
        ["debt scheme - floater fund", "income/debt oriented schemes - floating interest rates fund"],
    ),
    # Index & Solution (5)
    (
        "Index & Solution",
        "index-funds",
        "Index Funds",
        [
            "other scheme - index funds",
            "index funds - equity funds",
            "index funds - debt funds",
            "index funds - hybrid fund",
        ],
    ),
    (
        "Index & Solution",
        "retirement",
        "Retirement",
        [
            "solution oriented scheme - retirement fund",
            "solution oriented schemes ** - retirement fund",
        ],
    ),
    (
        "Index & Solution",
        "childrens",
        "Children's",
        [
            "solution oriented scheme - children's fund",
            "solution oriented scheme - childrens fund",
            "children's fund - childrens' fund",
        ],
    ),
    (
        "Index & Solution",
        "fof-domestic",
        "FoF (Domestic)",
        [
            "other scheme - fof domestic",
            "fund of funds scheme (domestic) - fund of funds scheme (domestic)",
        ],
    ),
    (
        "Index & Solution",
        "fof-overseas",
        "FoF (Overseas)",
        [
            "other scheme - fof overseas",
            "overseas fund of funds - fund of funds investing overseas",
        ],
    ),
]

_AMFI_CATEGORY_LOOKUP: dict[str, tuple[str, str, str, int]] = {}
for idx, (grp, cat_id, cat_name, aliases) in enumerate(CATEGORY_DEFINITIONS):
    for alias in aliases:
        _AMFI_CATEGORY_LOOKUP[alias] = (grp, cat_id, cat_name, idx)

_OPEN_ENDED_RE = re.compile(r"^Open Ended Schemes\((.+)\)$", re.IGNORECASE)

_EXCLUDED_PATTERNS = re.compile(
    r"\b("
    r"regular|idcw|dividend|div|payout|reinvest(?:ment)?|"
    r"bonus|segregated|institutional|unclaimed"
    r")\b|"
    r"\bsuper\s+inst\b",
    re.IGNORECASE,
)
_DIRECT_RE = re.compile(r"\bdirect\b", re.IGNORECASE)
_GROWTH_RE = re.compile(r"\bgrowth\b", re.IGNORECASE)
_DIVIDEND_YIELD_RE = re.compile(r"\bdividend\s+yield\b", re.IGNORECASE)

_CLEAN_PATTERNS = [
    re.compile(r"\s*[-–—]?\s*\bDirect\s*Plan\b.*$", re.IGNORECASE),
    re.compile(r"\s*[-–—]?\s*\bGrowth(?:\s+(?:Option|Plan))?\s*[-–—]?\s*\bDirect\b.*$", re.IGNORECASE),
    re.compile(r"\s*[-–—]?\s*\bDirect\s*[-–—]?\s*Growth\b.*$", re.IGNORECASE),
    re.compile(r"\s*[-–—]?\s*\bDirect\s+(?:Option|Plan)\b.*$", re.IGNORECASE),
    re.compile(r"\s*[-–—]?\s*\bGrowth\s*(?:Option|Plan)?\s*$", re.IGNORECASE),
    re.compile(r"\s*\(G\)\s*$", re.IGNORECASE),
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("mf_tracker")


@dataclass(frozen=True)
class SchemeSnapshot:
    scheme_code: str
    raw_name: str
    clean_name: str
    group: str
    category_id: str
    category_name: str
    category_order: int
    nav: float
    iso_date: str
    isin_growth: str = ""


def normalize_category_header(line: str) -> tuple[str, str, str, int] | None:
    """Match an AMFI 'Open Ended Schemes(...)' header to canonical category info."""
    stripped = line.strip().replace("\u2019", "'").replace("\u2018", "'")
    match = _OPEN_ENDED_RE.match(stripped)
    if not match:
        return None
    inner = re.sub(r"\s+", " ", match.group(1)).strip().lower()
    return _AMFI_CATEGORY_LOOKUP.get(inner)


def is_eligible_direct_growth(scheme_name: str) -> bool:
    """Return True strictly for Direct Plan - Growth mutual fund variants."""
    if not scheme_name:
        return False
    # Preserve schemes whose fund name itself contains "Dividend Yield".
    sanitized = _DIVIDEND_YIELD_RE.sub(" ", scheme_name)
    if _EXCLUDED_PATTERNS.search(sanitized):
        return False
    return bool(_DIRECT_RE.search(scheme_name) and _GROWTH_RE.search(scheme_name))


def clean_fund_name(raw_name: str) -> str:
    """Strip Direct Plan / Growth suffixes for clean leaderboard display."""
    cleaned = re.sub(r"\s+", " ", raw_name).strip()
    for pattern in _CLEAN_PATTERNS:
        candidate = pattern.sub("", cleaned).strip(" -–—")
        if candidate:
            cleaned = candidate
    return cleaned


def parse_amfi_date(date_str: str) -> str | None:
    """Convert AMFI DD-Mon-YYYY date string to ISO YYYY-MM-DD."""
    try:
        return datetime.strptime(date_str.strip(), "%d-%b-%Y").date().isoformat()
    except ValueError:
        return None


def parse_mfapi_date(date_str: str) -> str | None:
    """Convert MFapi.in DD-MM-YYYY date string to ISO YYYY-MM-DD."""
    try:
        return datetime.strptime(date_str.strip(), "%d-%m-%Y").date().isoformat()
    except ValueError:
        return None


def parse_amfi_nav_text(
    content: str,
    enabled_categories: frozenset[str] | None = DEFAULT_ENABLED_CATEGORIES,
) -> dict[str, SchemeSnapshot]:
    """Parse AMFI NAVAll.txt content into eligible Direct-Growth SchemeSnapshots."""
    schemes: dict[str, SchemeSnapshot] = {}
    current_category: tuple[str, str, str, int] | None = None
    in_open_ended_section = False

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if ";" not in line:
            if line.lower().startswith("open ended schemes("):
                current_category = normalize_category_header(line)
                if (
                    current_category is not None
                    and enabled_categories is not None
                    and current_category[1] not in enabled_categories
                ):
                    current_category = None
                in_open_ended_section = current_category is not None
            elif line.lower().startswith(("close ended schemes", "interval fund schemes")):
                current_category = None
                in_open_ended_section = False
            continue

        if not in_open_ended_section or current_category is None:
            continue

        parts = line.split(";")
        if len(parts) >= 8:
            scheme_code = parts[0].strip()
            isin_growth = parts[1].strip()
            raw_name = parts[3].strip()
            plan = parts[4].strip()
            option = parts[5].strip()
            nav_str = parts[6].strip()
            date_str = parts[7].strip()
            eligibility_text = f"{raw_name} - {plan} - {option}"
        elif len(parts) >= 6:
            scheme_code = parts[0].strip()
            isin_growth = parts[1].strip()
            raw_name = parts[3].strip()
            nav_str = parts[4].strip()
            date_str = parts[5].strip()
            eligibility_text = raw_name
        else:
            continue

        if isin_growth == "-":
            isin_growth = ""

        if not scheme_code.isdigit():
            continue

        if not is_eligible_direct_growth(eligibility_text):
            continue

        try:
            nav = float(nav_str)
        except ValueError:
            continue
        if nav <= 0:
            continue

        iso_date = parse_amfi_date(date_str)
        if not iso_date:
            continue

        group, cat_id, cat_name, cat_order = current_category
        schemes[scheme_code] = SchemeSnapshot(
            scheme_code=scheme_code,
            raw_name=raw_name,
            clean_name=clean_fund_name(raw_name),
            group=group,
            category_id=cat_id,
            category_name=cat_name,
            category_order=cat_order,
            nav=nav,
            iso_date=iso_date,
            isin_growth=isin_growth,
        )

    return schemes


def merge_history_entries(
    existing: list[list[Any]],
    incoming: list[tuple[str, float]],
    max_entries: int = MAX_HISTORY_ENTRIES,
) -> list[list[Any]]:
    """Merge [iso_date, nav] pairs, deduplicate by date, sort ascending, and cap length."""
    by_date: dict[str, float] = {}
    for item in existing:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            d_str, val = item[0], item[1]
            if isinstance(d_str, str) and isinstance(val, (int, float)) and val > 0:
                by_date[d_str] = float(val)

    for d_str, val in incoming:
        if val > 0:
            by_date[d_str] = float(val)

    sorted_items = sorted(by_date.items(), key=lambda kv: kv[0])
    if len(sorted_items) > max_entries:
        sorted_items = sorted_items[-max_entries:]

    return [[d_str, round(val, 6)] for d_str, val in sorted_items]


def load_history_cache(path: Path) -> dict[str, list[list[Any]]]:
    """Load gzipped history_cache.json.gz if present and valid."""
    if not path.exists():
        return {}
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {
                str(k): v
                for k, v in data.items()
                if isinstance(v, list)
            }
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to load cache at %s (%s); starting fresh.", path, exc)
    return {}


def load_fund_meta_cache(path: Path) -> dict[str, dict[str, Any]]:
    """Load cached fund metadata (expense_ratio, aum_cr) keyed by scheme_code."""
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to load fund meta cache at %s (%s); starting fresh.", path, exc)
    return {}


def save_json_atomic(path: Path, payload: Any, gzipped: bool = False) -> None:
    """Write JSON (optionally gzipped) atomically via a temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    if gzipped:
        with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=9) as fh:
            json.dump(payload, fh, separators=(",", ":"))
    else:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
    os.replace(tmp_path, path)


async def fetch_text(session: Any, url: str) -> str:
    """Fetch UTF-8 text from URL with retry."""
    import aiohttp

    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            async with session.get(url) as resp:
                resp.raise_for_status()
                raw = await resp.read()
                return raw.decode("utf-8", errors="replace")
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            last_exc = exc
            await asyncio.sleep(1.5 * (2**attempt))
    raise RuntimeError(f"Failed to fetch {url}: {last_exc}")


async def fetch_mfapi_history(
    session: Any,
    semaphore: asyncio.Semaphore,
    scheme_code: str,
    cutoff_iso: str,
) -> tuple[str, list[tuple[str, float]]]:
    """Fetch historical NAVs for a single scheme from MFapi.in."""
    import aiohttp

    url = MFAPI_SCHEME_URL.format(scheme_code=scheme_code)
    async with semaphore:
        for attempt in range(3):
            try:
                async with session.get(url) as resp:
                    if resp.status == 404:
                        return scheme_code, []
                    if resp.status == 429 or resp.status >= 500:
                        await asyncio.sleep(1.0 * (2**attempt))
                        continue
                    resp.raise_for_status()
                    payload = await resp.json(content_type=None)
                    entries: list[tuple[str, float]] = []
                    for row in payload.get("data", []):
                        iso_date = parse_mfapi_date(str(row.get("date", "")))
                        if not iso_date or iso_date < cutoff_iso:
                            continue
                        try:
                            nav = float(row.get("nav", 0))
                        except (TypeError, ValueError):
                            continue
                        if nav > 0:
                            entries.append((iso_date, nav))
                    return scheme_code, entries
            except (aiohttp.ClientError, asyncio.TimeoutError, json.JSONDecodeError):
                if attempt < 2:
                    await asyncio.sleep(1.0 * (2**attempt))
    return scheme_code, []


async def fetch_kuvera_metadata(
    session: Any,
    semaphore: asyncio.Semaphore,
    scheme_code: str,
    isin: str,
) -> tuple[str, dict[str, Any]]:
    """Fetch expense_ratio and AUM (in Cr) by ISIN from Captnemo Kuvera mirror."""
    import aiohttp

    if not isin:
        return scheme_code, {}
    url = KUVERA_ISIN_URL.format(isin=isin)
    async with semaphore:
        for attempt in range(2):
            try:
                async with session.get(url) as resp:
                    if resp.status == 404:
                        return scheme_code, {}
                    if resp.status == 429 or resp.status >= 500:
                        await asyncio.sleep(1.0 * (2**attempt))
                        continue
                    resp.raise_for_status()
                    payload = await resp.json(content_type=None)
                    item = payload[0] if isinstance(payload, list) and payload else payload
                    if not isinstance(item, dict):
                        return scheme_code, {}
                    meta: dict[str, Any] = {}
                    raw_er = item.get("expense_ratio")
                    if raw_er is not None and str(raw_er).strip() != "":
                        try:
                            er_val = float(raw_er)
                            if er_val >= 0:
                                meta["expense_ratio"] = round(er_val, 2)
                        except (TypeError, ValueError):
                            pass
                    raw_aum = item.get("aum")
                    if raw_aum is not None and str(raw_aum).strip() != "":
                        try:
                            # Kuvera AUM is in units of INR 10 lakh (millions) -> divide by 10 for Crores
                            aum_val = float(raw_aum) / 10.0
                            if aum_val >= 0:
                                meta["aum_cr"] = round(aum_val, 1)
                        except (TypeError, ValueError):
                            pass
                    return scheme_code, meta
            except (aiohttp.ClientError, asyncio.TimeoutError, json.JSONDecodeError):
                if attempt == 0:
                    await asyncio.sleep(1.0)
    return scheme_code, {}


def compute_return_pct(
    past_nav: float,
    latest_nav: float,
    base_date: str,
    latest_date: str,
    trading_days: int,
) -> float:
    """Absolute return for horizons up to 1 year (252 sessions), CAGR beyond."""
    growth = latest_nav / past_nav
    if trading_days > 252:
        days = (date.fromisoformat(latest_date) - date.fromisoformat(base_date)).days
        growth = growth ** (365.25 / days)
    return (growth - 1.0) * 100.0


def _months_before(day: date, months: int) -> date:
    """Calendar-month offset, clamped to the target month's last day."""
    year, month0 = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month0 + 1, min(day.day, monthrange(year, month0 + 1)[1]))


def _competition_ranks(values: dict[str, float], reverse: bool) -> dict[str, int]:
    """1, 1, 3 style ranks: equal values share a rank."""
    ordered = sorted(values.values(), reverse=reverse)
    first = {}
    for position, value in enumerate(ordered, start=1):
        first.setdefault(value, position)
    return {key: first[value] for key, value in values.items()}


def _nav_on(history: list, dates: list[str], day: date) -> float | None:
    """Last NAV on or before the day (never after), at most MAX_NAV_GAP_DAYS old."""
    i = bisect_right(dates, day.isoformat()) - 1
    if i < 0 or (day - date.fromisoformat(dates[i])).days > MAX_NAV_GAP_DAYS:
        return None
    return history[i][1] if history[i][1] > 0 else None


def average_weekly_return(history: list, as_of: date, weeks: int) -> float | None:
    """Mean of back-to-back 1-week returns; None unless every week is available."""
    dates = [d for d, _ in history]
    navs = [_nav_on(history, dates, as_of - timedelta(days=7 * k)) for k in range(weeks + 1)]
    if not all(navs):
        return None
    return sum((now / past - 1.0) * 100.0 for now, past in zip(navs, navs[1:])) / weeks


def compute_consistency(
    schemes: list[SchemeSnapshot], cache: dict[str, list[list[Any]]]
) -> dict[str, Any]:
    """Sum of 52 weekly and 12 monthly category ranks (lower is better)."""
    histories = {s.scheme_code: cache.get(s.scheme_code, []) for s in schemes}
    latest = [h[-1][0] for h in histories.values() if h]
    if not latest:
        return {"as_of": None, "eligible": 0, "rows": []}
    # Latest date every fund has reported, so all windows end together
    as_of = date.fromisoformat(min(latest))
    weekly = [(as_of - timedelta(days=7 * (k + 1)), as_of - timedelta(days=7 * k)) for k in range(52)]
    monthly = [(_months_before(as_of, k + 1), _months_before(as_of, k)) for k in range(12)]

    # returns[code] = 64 window returns; only complete funds enter the universe
    returns: dict[str, list[float]] = {}
    for code, history in histories.items():
        dates = [d for d, _ in history]
        nav_on = partial(_nav_on, history, dates)

        values = []
        for start, end in weekly + monthly:
            past, now = nav_on(start), nav_on(end)
            if past is None or now is None:
                break
            values.append(round((now / past - 1.0) * 100.0, 10))
        else:
            returns[code] = values

    ranks: dict[str, list[int]] = {code: [] for code in returns}
    for window in range(len(weekly) + len(monthly)):
        for code, rank in _competition_ranks({c: v[window] for c, v in returns.items()}, True).items():
            ranks[code].append(rank)

    totals = {code: sum(r) for code, r in ranks.items()}
    positions = _competition_ranks(totals, False)

    rows = []
    for s in schemes:
        code = s.scheme_code
        row: dict[str, Any] = {"scheme_code": code, "name": s.clean_name, "rank": None, "score": None}
        if code in ranks:
            week, month = ranks[code][:52], ranks[code][52:]
            history = histories[code]
            start = _months_before(as_of, 12)
            dates = [d for d, _ in history]
            base = _nav_on(history, dates, start)
            path = [base] + [v for d, v in history if start.isoformat() < d <= as_of.isoformat()]
            peak, drawdown = base, 0.0
            for nav in path:
                peak = max(peak, nav)
                drawdown = min(drawdown, nav / peak - 1.0)
            row.update(
                return_1y=round((path[-1] / base - 1.0) * 100.0, 2),
                max_drawdown=round(drawdown * 100.0, 2),
                rank=positions[code],
                score=totals[code],
                weekly_score=sum(week),
                monthly_score=sum(month),
                avg_weekly_rank=round(sum(week) / 52, 2),
                avg_monthly_rank=round(sum(month) / 12, 2),
                weeks_top10=sum(r <= TOP_N for r in week),
                months_top10=sum(r <= TOP_N for r in month),
            )
        rows.append(row)
    # Ineligible funds last; name then code keeps equal scores deterministic
    rows.sort(key=lambda r: (r["score"] is None, r["score"] or 0, r["name"], r["scheme_code"]))
    return {"as_of": as_of.isoformat(), "eligible": len(ranks), "rows": rows}


def compute_top10_average_index(
    top_candidates: list[tuple[float, str, SchemeSnapshot, str, float]],
    all_candidates: list[tuple[float, str, SchemeSnapshot, str, float]],
    cache: dict[str, list[list[Any]]],
    trading_days: int,
) -> tuple[list[list[Any]], dict[str, list[float]]]:
    """Compute Top-10 equal-weighted index (base 100) and aligned series for all candidates."""
    if not top_candidates:
        return [], {}

    top_series: list[dict[str, float]] = []
    all_dates: set[str] = set()

    for _, _, snap, _, _ in top_candidates:
        history = cache.get(snap.scheme_code, [])
        if len(history) < trading_days + 1:
            continue
        window = history[-1 - trading_days :]
        base_nav = window[0][1]
        if base_nav <= 0:
            continue
        normalized: dict[str, float] = {}
        for d_str, nav in window:
            normalized[d_str] = (nav / base_nav) * 100.0
            all_dates.add(d_str)
        top_series.append(normalized)

    if not top_series or not all_dates:
        return [], {}

    sorted_dates = sorted(all_dates)
    last_known_top: list[float] = [100.0] * len(top_series)
    avg_result: list[list[Any]] = []

    for d_str in sorted_dates:
        total = 0.0
        for idx, series in enumerate(top_series):
            if d_str in series:
                last_known_top[idx] = series[d_str]
            total += last_known_top[idx]
        avg_val = total / len(top_series)
        avg_result.append([d_str, round(avg_val, 2)])

    # Align every ranked candidate's normalized series to sorted_dates for chart overlay
    per_fund: dict[str, list[float]] = {}
    for _, _, snap, _, _ in all_candidates:
        history = cache.get(snap.scheme_code, [])
        if len(history) < trading_days + 1:
            continue
        window = history[-1 - trading_days :]
        base_nav = window[0][1]
        if base_nav <= 0:
            continue
        by_date = {d_str: (nav / base_nav) * 100.0 for d_str, nav in window}
        last_val = 100.0
        aligned: list[float] = []
        for d_str in sorted_dates:
            if d_str in by_date:
                last_val = by_date[d_str]
            aligned.append(round(last_val, 2))
        per_fund[snap.scheme_code] = aligned

    return avg_result, per_fund


def find_benchmarks(nav_text: str) -> dict[str, SchemeSnapshot]:
    """Pick the index fund that stands in for each category's TRI benchmark."""
    found: dict[str, SchemeSnapshot] = {}
    for snap in parse_amfi_nav_text(nav_text, enabled_categories=None).values():
        name = " ".join(snap.clean_name.lower().replace("-", " ").split())
        name = name.replace("small cap", "smallcap").replace("mid cap", "midcap")
        for category_id, wanted in BENCHMARK_FUNDS.items():
            if wanted in name:
                found[category_id] = snap
    for category_id in sorted(BENCHMARK_FUNDS.keys() - found.keys()):
        logger.warning("No benchmark index fund found for %s.", category_id)
    return found


def benchmark_series(history: list, chart: list) -> list[float]:
    """Benchmark rebased to 100 on the chart's dates; empty if history falls short."""
    dates = [d for d, _ in history]
    navs = [_nav_on(history, dates, date.fromisoformat(d)) for d, _ in chart]
    if not navs or not all(navs):
        return []
    return [round(nav / navs[0] * 100.0, 2) for nav in navs]


def compute_rankings(
    schemes: dict[str, SchemeSnapshot],
    cache: dict[str, list[list[Any]]],
    lookback_days: int,
    generated_at: datetime | None = None,
    fund_meta: dict[str, dict[str, Any]] | None = None,
    benchmarks: dict[str, SchemeSnapshot] | None = None,
) -> dict[str, Any]:
    """Compute leaderboards per SEBI category and trailing horizon."""
    now_utc = generated_at or datetime.now(timezone.utc)
    meta_map = fund_meta or {}

    by_category: dict[str, list[SchemeSnapshot]] = {}
    for snap in schemes.values():
        by_category.setdefault(snap.category_id, []).append(snap)

    category_results: list[dict[str, Any]] = []
    global_latest_date = ""

    # Sort categories by canonical order
    ordered_cats = sorted(
        by_category.items(),
        key=lambda item: item[1][0].category_order,
    )

    for cat_id, cat_schemes in ordered_cats:
        cat_meta = cat_schemes[0]
        # Determine newest reporting date in this category
        cat_newest_iso = max(s.iso_date for s in cat_schemes)
        cat_newest_dt = date.fromisoformat(cat_newest_iso)
        if cat_newest_iso > global_latest_date:
            global_latest_date = cat_newest_iso

        # Exclude stale/frozen schemes (> 10 calendar days behind category's newest date)
        fresh_schemes = [
            s
            for s in cat_schemes
            if (cat_newest_dt - date.fromisoformat(s.iso_date)).days <= STALE_DAYS_THRESHOLD
        ]

        # Category-wide low/high ranges across all fresh schemes in this category
        er_values = [
            meta_map[s.scheme_code]["expense_ratio"]
            for s in fresh_schemes
            if s.scheme_code in meta_map and "expense_ratio" in meta_map[s.scheme_code]
        ]
        aum_values = [
            meta_map[s.scheme_code]["aum_cr"]
            for s in fresh_schemes
            if s.scheme_code in meta_map and "aum_cr" in meta_map[s.scheme_code]
        ]
        category_ranges = {
            "expense_ratio": (
                {"min": min(er_values), "max": max(er_values)} if er_values else None
            ),
            "aum_cr": (
                {"min": min(aum_values), "max": max(aum_values)} if aum_values else None
            ),
        }

        rankings_by_horizon: dict[str, list[dict[str, Any]]] = {}
        charts_by_horizon: dict[str, list[list[Any]]] = {}
        counts_by_horizon: dict[str, int] = {}

        for horizon_key, _, trading_days in HORIZONS:
            candidates: list[tuple[float, str, SchemeSnapshot, str, float]] = []
            required_len = trading_days + 1

            for s in fresh_schemes:
                history = cache.get(s.scheme_code, [])
                if len(history) < required_len:
                    continue
                latest_date, latest_nav = history[-1]
                base_date, past_nav = history[-1 - trading_days]
                if past_nav <= 0 or latest_nav <= 0:
                    continue
                ret_pct = compute_return_pct(
                    past_nav, latest_nav, base_date, latest_date, trading_days
                )
                candidates.append((ret_pct, s.clean_name, s, base_date, latest_nav))

            # Sort descending by return, ascending by clean name for deterministic ties
            candidates.sort(key=lambda item: (-item[0], item[1]))
            counts_by_horizon[horizon_key] = len(candidates)
            top_candidates = candidates[:TOP_N]

            avg_chart, per_fund_series = compute_top10_average_index(
                top_candidates, candidates, cache, trading_days
            )
            # Every fund's rolling windows end on the same date
            as_of = date.fromisoformat(min((cache[c[2].scheme_code][-1][0] for c in candidates), default=cat_newest_iso))
            weeks = ROLLING_WEEKS[horizon_key]
            rolling = {
                c[2].scheme_code: c[0] if weeks == 1
                else average_weekly_return(cache[c[2].scheme_code], as_of, weeks)
                for c in candidates
            }
            rankings_by_horizon[horizon_key] = [
                {
                    "rank": rank,
                    "scheme_code": snap.scheme_code,
                    "name": snap.clean_name,
                    "return_pct": round(ret_pct, 2),
                    "rolling_pct": None if rolling[snap.scheme_code] is None else round(rolling[snap.scheme_code], 3),
                    "latest_nav": round(latest_nav, 4),
                    "latest_date": snap.iso_date,
                    "base_date": base_date,
                    "expense_ratio": meta_map.get(snap.scheme_code, {}).get("expense_ratio"),
                    "aum_cr": meta_map.get(snap.scheme_code, {}).get("aum_cr"),
                    "series": per_fund_series.get(snap.scheme_code, []),
                }
                for rank, (ret_pct, _, snap, base_date, latest_nav) in enumerate(
                    candidates, start=1
                )
            ]
            charts_by_horizon[horizon_key] = avg_chart

        benchmark = None
        snap = (benchmarks or {}).get(cat_id)
        if snap:
            history = cache.get(snap.scheme_code, [])
            benchmark = {
                "name": snap.clean_name,
                "charts": {k: benchmark_series(history, v) for k, v in charts_by_horizon.items()},
            }

        category_results.append(
            {
                "benchmark": benchmark,
                "id": cat_id,
                "name": cat_meta.category_name,
                "group": cat_meta.group,
                "latest_nav_date": cat_newest_iso,
                "eligible_schemes": len(fresh_schemes),
                "ranges": category_ranges,
                "counts": counts_by_horizon,
                "rankings": rankings_by_horizon,
                "charts": charts_by_horizon,
                "consistency": compute_consistency(fresh_schemes, cache),
            }
        )

    return {
        "metadata": {
            "generated_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "latest_nav_date": global_latest_date,
            "lookback_days": lookback_days,
            "total_schemes_tracked": len(schemes),
            "total_categories": len(category_results),
            "horizons": [
                {"key": key, "label": label, "trading_days": days}
                for key, label, days in HORIZONS
            ],
            "groups": GROUP_ORDER,
        },
        "categories": category_results,
    }


async def run_pipeline(
    repo_root: Path,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    force_full_sync: bool = False,
    concurrency: int = DEFAULT_CONCURRENCY,
    enabled_categories: frozenset[str] | None = DEFAULT_ENABLED_CATEGORIES,
) -> None:
    """Execute end-to-end AMFI fetch, MFapi.in backfill, cache update, and ranking build."""
    import aiohttp

    cache_path = repo_root / "docs" / "data" / "history_cache.json.gz"
    meta_cache_path = repo_root / "docs" / "data" / "fund_meta_cache.json"
    rankings_path = repo_root / "docs" / "data" / "rankings.json"

    now_ist = datetime.now(IST)
    is_sunday_sync = now_ist.weekday() == 6
    do_full_sync = force_full_sync or is_sunday_sync

    timeout = aiohttp.ClientTimeout(total=60, connect=15)
    connector = aiohttp.TCPConnector(limit=concurrency)
    headers = {"User-Agent": "IndiaMFTracker/1.0 (+https://github.com)"}

    async with aiohttp.ClientSession(
        timeout=timeout, connector=connector, headers=headers
    ) as session:
        logger.info("Fetching AMFI NAVAll.txt...")
        nav_text = await fetch_text(session, AMFI_NAV_URL)
        schemes = parse_amfi_nav_text(nav_text, enabled_categories=enabled_categories)
        logger.info("Parsed %d active Direct-Growth open-ended schemes.", len(schemes))
        benchmarks = find_benchmarks(nav_text)
        # Benchmarks need NAV history too, but are never ranked
        nav_schemes = {**schemes, **{s.scheme_code: s for s in benchmarks.values()}}

        cache = load_history_cache(cache_path)
        logger.info("Loaded %d schemes from history cache.", len(cache))

        if do_full_sync:
            to_backfill = list(nav_schemes.keys())
            logger.info(
                "Running full MFapi.in backfill (%s) for %d schemes (lookback=%d days)...",
                "force_full_sync" if force_full_sync else "weekly Sunday sync",
                len(to_backfill),
                lookback_days,
            )
        else:
            to_backfill = [
                code for code in nav_schemes if code not in cache or len(cache[code]) == 0
            ]
            logger.info(
                "Incremental mode: %d new/empty schemes require MFapi.in backfill.",
                len(to_backfill),
            )

        if to_backfill:
            cutoff_iso = (now_ist.date() - timedelta(days=lookback_days)).isoformat()
            semaphore = asyncio.Semaphore(concurrency)
            tasks = [
                fetch_mfapi_history(session, semaphore, code, cutoff_iso)
                for code in to_backfill
            ]
            completed = 0
            for coro in asyncio.as_completed(tasks):
                code, entries = await coro
                if entries:
                    existing = [] if do_full_sync else cache.get(code, [])
                    cache[code] = merge_history_entries(existing, entries)
                completed += 1
                if completed % 250 == 0 or completed == len(tasks):
                    logger.info("Backfilled %d / %d schemes...", completed, len(tasks))

        # Apply nightly AMFI delta across all active schemes and prune inactive codes
        updated_cache: dict[str, list[list[Any]]] = {}
        for code, snap in nav_schemes.items():
            updated_cache[code] = merge_history_entries(
                cache.get(code, []),
                [(snap.iso_date, snap.nav)],
            )

        save_json_atomic(cache_path, updated_cache, gzipped=True)
        logger.info(
            "Saved history cache (%d schemes) to %s.", len(updated_cache), cache_path
        )

        # Refresh expense ratio and AUM on every run, as they change often
        fund_meta = load_fund_meta_cache(meta_cache_path)
        meta_targets = [
            (code, snap.isin_growth)
            for code, snap in schemes.items()
            if snap.isin_growth
        ]
        if meta_targets:
            logger.info("Fetching fund metadata (expense ratio & AUM) for %d schemes...", len(meta_targets))
            meta_sem = asyncio.Semaphore(concurrency)
            meta_tasks = [
                fetch_kuvera_metadata(session, meta_sem, code, isin)
                for code, isin in meta_targets
            ]
            for coro in asyncio.as_completed(meta_tasks):
                code, info = await coro
                if info:
                    # Merge, so a failed or partial response keeps the cached values
                    fund_meta[code] = {**fund_meta.get(code, {}), **info}

        pruned_meta = {
            code: fund_meta[code]
            for code in schemes
            if code in fund_meta
        }
        save_json_atomic(meta_cache_path, pruned_meta, gzipped=False)
        logger.info("Saved fund metadata cache (%d schemes) to %s.", len(pruned_meta), meta_cache_path)

        rankings = compute_rankings(
            schemes, updated_cache, lookback_days=lookback_days, fund_meta=pruned_meta,
            benchmarks=benchmarks,
        )
        save_json_atomic(rankings_path, rankings, gzipped=False)
        logger.info(
            "Saved rankings (%d categories) to %s.",
            rankings["metadata"]["total_categories"],
            rankings_path,
        )


def parse_bool_env(val: str | None) -> bool:
    return (val or "").strip().lower() in {"1", "true", "yes", "y"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Update Indian Mutual Fund rankings.")
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=int(os.environ.get("LOOKBACK_DAYS", DEFAULT_LOOKBACK_DAYS)),
        help="Calendar days to fetch during MFapi.in backfill (14 for MVP, 400 for full).",
    )
    parser.add_argument(
        "--force-full-sync",
        action="store_true",
        default=parse_bool_env(os.environ.get("FORCE_FULL_SYNC")),
        help="Force full MFapi.in historical backfill for all active schemes.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=int(os.environ.get("CONCURRENCY", DEFAULT_CONCURRENCY)),
        help="Max concurrent MFapi.in requests.",
    )
    parser.add_argument(
        "--all-categories",
        action="store_true",
        default=parse_bool_env(os.environ.get("ALL_CATEGORIES")),
        help="Track all SEBI categories instead of only Large, Mid, and Small Cap.",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    enabled_categories = None if args.all_categories else DEFAULT_ENABLED_CATEGORIES
    asyncio.run(
        run_pipeline(
            repo_root=repo_root,
            lookback_days=args.lookback_days,
            force_full_sync=args.force_full_sync,
            concurrency=args.concurrency,
            enabled_categories=enabled_categories,
        )
    )


if __name__ == "__main__":
    main()
