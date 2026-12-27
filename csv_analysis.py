"""Temporary, provenance-aware analysis of user-exported market CSVs."""

from __future__ import annotations

import csv
import hashlib
import io
import math
import statistics
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse


MAX_CSV_BYTES = 5 * 1024 * 1024
MIN_HISTORY_DAYS = 365 * 5 - 90
MAX_PRICE_AGE_DAYS = 14
MAX_WEATHER_ISSUE_AGE_DAYS = 3
MAX_WEATHER_HORIZON_DAYS = 10

ALIASES = {
    "date": ("date", "arrival_date", "observation_date", "price_date"),
    "market": ("market", "market_name", "mandi"),
    "commodity": ("commodity", "commodity_name", "crop"),
    "variety": ("variety", "grade", "commodity_variety"),
    "modal_price": ("modal_price", "modalprice", "price", "modal_rate"),
    "arrivals": ("arrivals", "arrival", "arrival_qty", "arrivals_tonnes"),
    "unit": ("unit", "price_unit", "price_basis"),
    "issued_at": ("issued_at", "issue_time", "forecast_issue_date"),
    "valid_at": ("valid_at", "valid_time", "forecast_date", "date"),
    "location": ("location", "district", "place", "station"),
    "rainfall_mm": ("rainfall_mm", "rainfall", "rain_mm"),
    "min_temp_c": ("min_temp_c", "minimum_temperature", "min_temperature"),
    "max_temp_c": ("max_temp_c", "maximum_temperature", "max_temperature"),
    "warning": ("warning", "weather_warning", "advisory"),
    "period": ("period", "month", "year_month"),
    "export_quantity": ("export_quantity", "quantity", "export_qty"),
    "export_unit": ("export_unit", "quantity_unit", "unit"),
}


class CsvAnalysisError(ValueError):
    """Raised when exported inputs are missing or fail quality checks."""


def _parse_date(value: str, field: str) -> date:
    text = value.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m", "%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError as error:
        raise CsvAnalysisError(f"Invalid {field} date: {text!r}.") from error


def _normalise_header(value: str) -> str:
    return "".join(char for char in value.strip().lower() if char.isalnum())


def _read_rows(csv_text: str, source: str, fields: tuple[str, ...]) -> list[dict[str, str]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise CsvAnalysisError(f"{source} CSV is required.")
    if len(csv_text.encode("utf-8")) > MAX_CSV_BYTES:
        raise CsvAnalysisError(f"{source} CSV exceeds the 5 MB limit.")
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise CsvAnalysisError(f"{source} CSV must include a header row.")
    header_map = {_normalise_header(header): header for header in reader.fieldnames if header}
    resolved = {}
    for field in fields:
        candidates = {_normalise_header(alias) for alias in ALIASES[field]}
        match = next((header for key, header in header_map.items() if key in candidates), None)
        if match is None:
            raise CsvAnalysisError(
                f"{source} CSV is missing the {field!r} column. "
                f"Accepted headers include: {', '.join(ALIASES[field])}."
            )
        resolved[field] = match
    result = []
    for row in reader:
        if any(not isinstance(value, (str, type(None))) for value in row.values()):
            raise CsvAnalysisError(f"{source} CSV contains a malformed row with extra columns.")
        if not row or all(not (value or "").strip() for value in row.values()):
            continue
        result.append({field: (row.get(header) or "").strip() for field, header in resolved.items()})
    if not result:
        raise CsvAnalysisError(f"{source} CSV contains no data rows.")
    return result


def _number(value: str, field: str, *, allow_blank: bool = False) -> float | None:
    if not value and allow_blank:
        return None
    try:
        number = float(value.replace(",", ""))
    except (AttributeError, ValueError) as error:
        raise CsvAnalysisError(f"Invalid numeric value for {field}: {value!r}.") from error
    if not math.isfinite(number):
        raise CsvAnalysisError(f"Invalid numeric value for {field}: {value!r}.")
    return number


def _metadata(csv_text: str, label: str, source_url: str, row_count: int) -> dict:
    source_url = source_url.strip() if isinstance(source_url, str) else ""
    parsed = urlparse(source_url)
    allowed_hosts = {
        "data.gov.in", "api.data.gov.in", "agmarknet.gov.in",
        "mausam.imd.gov.in", "imd.gov.in", "tradestat.commerce.gov.in",
        "indianspices.com", "www.indianspices.com",
    }
    safe_url = source_url if parsed.scheme == "https" and parsed.hostname in allowed_hosts else ""
    return {
        "label": label,
        "source_url": safe_url,
        "provenance_status": "user_provided_unverified",
        "rows_read": row_count,
        "sha256": hashlib.sha256(csv_text.encode("utf-8")).hexdigest(),
    }


def _weekly_series(observations: list[tuple[date, float]]) -> list[tuple[date, float]]:
    buckets: dict[date, list[float]] = defaultdict(list)
    for observed, price in observations:
        week_start = observed - timedelta(days=observed.weekday())
        buckets[week_start].append(price)
    return [(week, statistics.median(values)) for week, values in sorted(buckets.items())]


def _trend_forecast(series: list[tuple[date, float]], horizon_days: int) -> dict[str, float]:
    recent = series[-26:]
    if len(recent) < 8:
        raise CsvAnalysisError("At least eight weekly price observations are needed to estimate a trend.")
    base_date = recent[0][0]
    x_values = [(observed - base_date).days / 7 for observed, _ in recent]
    y_values = [price for _, price in recent]
    x_mean = statistics.mean(x_values)
    y_mean = statistics.mean(y_values)
    denominator = sum((x - x_mean) ** 2 for x in x_values)
    if denominator == 0:
        raise CsvAnalysisError("The weekly price observations do not span enough time to estimate a trend.")
    slope = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_values, y_values)) / denominator
    weekly_change = max(-0.025, min(0.025, slope / y_mean))
    steps = horizon_days / 7
    estimate = y_values[-1] * (1 + weekly_change) ** steps
    residuals = [
        y - (y_mean + slope * (x - x_mean))
        for x, y in zip(x_values, y_values)
    ]
    residual_scale = max(statistics.pstdev(residuals), y_mean * 0.015)
    interval = residual_scale * math.sqrt(1 + steps) * 1.25
    return {
        "estimate": round(estimate, 2),
        "low": round(max(0, estimate - interval), 2),
        "high": round(estimate + interval, 2),
        "weekly_change_pct": round(weekly_change * 100, 2),
    }


def analyze_csv_exports(
    *,
    mandi_csv: str,
    weather_csv: str,
    demand_csv: str,
    origin_market: str,
    variety: str,
    quoted_price: float,
    quote_date: str,
    horizon_days: int,
    source_urls: dict[str, str] | None = None,
    today: date | None = None,
) -> dict:
    """Validate source exports in a temporary workspace and return a derived report."""
    today = today or date.today()
    if source_urls is None:
        source_urls = {}
    if not isinstance(origin_market, str) or origin_market not in {"GUNTUR", "WARANGAL"}:
        raise CsvAnalysisError("Origin must be GUNTUR or WARANGAL.")
    if not isinstance(variety, str) or not variety.strip():
        raise CsvAnalysisError("Enter the exact turmeric variety/grade to avoid mixing unlike products.")
    if (
        isinstance(quoted_price, bool)
        or not isinstance(quoted_price, (int, float))
        or not math.isfinite(quoted_price)
        or quoted_price <= 0
    ):
        raise CsvAnalysisError("Supplier quote must be a positive number.")
    if isinstance(horizon_days, bool) or not isinstance(horizon_days, int) or horizon_days not in {7, 15, 30}:
        raise CsvAnalysisError("Forecast horizon must be 7, 15, or 30 days.")
    if not isinstance(quote_date, str):
        raise CsvAnalysisError("Seller quote date is required.")
    quoted_at = _parse_date(quote_date, "seller quote")
    if quoted_at > today or (today - quoted_at).days > 3:
        raise CsvAnalysisError("Seller quote must be dated today or within the last 3 days.")
    if not isinstance(source_urls, dict):
        raise CsvAnalysisError("Source references must be a JSON object.")
    if any(not isinstance(content, str) for content in (mandi_csv, weather_csv, demand_csv)):
        raise CsvAnalysisError("All uploaded CSV contents must be text.")

    inputs = {"mandi.csv": mandi_csv, "weather.csv": weather_csv, "demand.csv": demand_csv}
    with tempfile.TemporaryDirectory(prefix="grainiq-analysis-") as temporary_dir:
        temp_root = Path(temporary_dir)
        for filename, content in inputs.items():
            (temp_root / filename).write_text(content, encoding="utf-8", newline="")

        price_rows = _read_rows(
            (temp_root / "mandi.csv").read_text(encoding="utf-8"),
            "Mandi",
            ("date", "market", "commodity", "variety", "modal_price", "arrivals", "unit"),
        )
        weather_rows = _read_rows(
            (temp_root / "weather.csv").read_text(encoding="utf-8"),
            "IMD weather forecast",
            ("issued_at", "valid_at", "location", "rainfall_mm", "min_temp_c", "max_temp_c", "warning"),
        )
        demand_rows = _read_rows(
            (temp_root / "demand.csv").read_text(encoding="utf-8"),
            "Official demand/trade",
            ("period", "commodity", "export_quantity", "export_unit"),
        )

        selected_variety = variety.strip().casefold()
        market_prices: list[tuple[date, float]] = []
        market_arrivals: list[tuple[date, float]] = []
        filtered_market_rows = 0
        for row in price_rows:
            if "turmeric" not in row["commodity"].casefold():
                continue
            if row["variety"].casefold() != selected_variety:
                continue
            market_name = row["market"].strip().casefold()
            if market_name != origin_market.casefold():
                continue
            unit = _normalise_header(row["unit"])
            if unit not in {"inrperquintal", "rsperquintal", "rsqtl", "rsperqtl"}:
                raise CsvAnalysisError(
                    f"Mandi prices must be INR per quintal; found unit {row['unit']!r}."
                )
            observed = _parse_date(row["date"], "observation")
            if observed > today:
                raise CsvAnalysisError("Mandi observations cannot be dated in the future.")
            if observed < today - timedelta(days=365 * 5 + 10):
                continue
            price = _number(row["modal_price"], "modal_price")
            arrivals = _number(row["arrivals"], "arrivals", allow_blank=True)
            if price is None or price <= 0 or (arrivals is not None and arrivals < 0):
                raise CsvAnalysisError("Mandi prices must be positive and arrivals cannot be negative.")
            market_prices.append((observed, price))
            if arrivals is not None:
                market_arrivals.append((observed, arrivals))
            filtered_market_rows += 1

        if filtered_market_rows == 0:
            raise CsvAnalysisError(
                f"No turmeric rows matched variety {variety!r} in {origin_market}."
            )

        oldest = min(observed for observed, _ in market_prices)
        newest = max(observed for observed, _ in market_prices)
        if (today - oldest).days < MIN_HISTORY_DAYS:
            raise CsvAnalysisError(
                f"Origin-market mandi history spans only {(today - oldest).days} days; "
                "at least 4 years 9 months of the requested five-year window is required."
            )
        if (today - newest).days > MAX_PRICE_AGE_DAYS:
            raise CsvAnalysisError(
                f"Origin-market mandi prices are stale; latest observation is {newest.isoformat()}."
            )
        if len(market_prices) < 60:
            raise CsvAnalysisError(
                f"Only {len(market_prices)} matching origin-market price observations were found; "
                "at least 60 are required for a historical trend."
            )

        weather = []
        for row in weather_rows:
            if row["location"].strip().casefold() not in {
                origin_market.casefold(), "guntur" if origin_market == "GUNTUR" else "warangal",
            }:
                continue
            issued = _parse_date(row["issued_at"], "forecast issue")
            valid = _parse_date(row["valid_at"], "forecast valid")
            if issued > today or valid < today or valid > today + timedelta(days=MAX_WEATHER_HORIZON_DAYS):
                continue
            if (today - issued).days > MAX_WEATHER_ISSUE_AGE_DAYS:
                continue
            rainfall = _number(row["rainfall_mm"], "rainfall_mm", allow_blank=True)
            minimum = _number(row["min_temp_c"], "min_temp_c", allow_blank=True)
            maximum = _number(row["max_temp_c"], "max_temp_c", allow_blank=True)
            if rainfall is None and minimum is None and maximum is None:
                continue
            if rainfall is not None and rainfall < 0:
                raise CsvAnalysisError("Forecast rainfall cannot be negative.")
            if minimum is not None and maximum is not None and minimum > maximum:
                raise CsvAnalysisError("Forecast minimum temperature cannot exceed maximum temperature.")
            weather.append({
                "issued_at": issued.isoformat(),
                "valid_at": valid.isoformat(),
                "location": row["location"],
                "rainfall_mm": rainfall,
                "min_temp_c": minimum,
                "max_temp_c": maximum,
                "warning": row["warning"] or None,
            })
        if not weather:
            raise CsvAnalysisError(
                f"No fresh IMD forecast rows for {origin_market.title()} were found. "
                "Expected forecast issue within 3 days and valid dates within the next 10 days."
            )

        exports = []
        for row in demand_rows:
            if "turmeric" not in row["commodity"].casefold():
                continue
            period = _parse_date(row["period"], "trade period")
            if period > today:
                continue
            quantity = _number(row["export_quantity"], "export_quantity")
            if quantity is None or quantity < 0:
                raise CsvAnalysisError("Trade/export quantities cannot be negative.")
            if not row["export_unit"]:
                raise CsvAnalysisError("Trade/export quantity units are required.")
            exports.append({
                "period": period.isoformat(),
                "export_quantity": quantity,
                "unit": row["export_unit"],
            })
        exports.sort(key=lambda item: item["period"])
        if len(exports) < 2:
            raise CsvAnalysisError("Turmeric export history needs a recent period and a comparable prior-year period.")
        latest_export = exports[-1]
        latest_period = _parse_date(latest_export["period"], "trade period")
        if (today - latest_period).days > 548:
            raise CsvAnalysisError("The latest turmeric trade/export observation is older than 18 months.")
        prior_year_export = next(
            (
                item for item in reversed(exports[:-1])
                if (
                    _parse_date(item["period"], "trade period").year == latest_period.year - 1
                    and _parse_date(item["period"], "trade period").month == latest_period.month
                )
            ),
            None,
        )
        if prior_year_export is None:
            raise CsvAnalysisError(
                "A same-month prior-year turmeric export observation is required for a seasonally comparable demand signal."
            )
        if latest_export["unit"].casefold() != prior_year_export["unit"].casefold():
            raise CsvAnalysisError("Latest and prior-year trade/export quantities must use the same unit.")
        export_change_pct = None
        if prior_year_export["export_quantity"] > 0:
            export_change_pct = round(
                (latest_export["export_quantity"] / prior_year_export["export_quantity"] - 1) * 100,
                2,
            )

        weekly_prices = _weekly_series(market_prices)
        current_observations = [
            price for observed, price in market_prices
            if observed >= today - timedelta(days=MAX_PRICE_AGE_DAYS)
        ]
        current_market_price = statistics.median(current_observations)
        current_four_weeks = [
            price for observed, price in weekly_prices
            if observed >= today - timedelta(days=28)
        ]
        recent_market_range = {
            "low": round(min(current_four_weeks), 2),
            "high": round(max(current_four_weeks), 2),
        }
        price_forecast = _trend_forecast(weekly_prices, horizon_days)
        forecast_change_pct = round(
            (price_forecast["estimate"] / current_market_price - 1) * 100, 2
        )
        quote_gap_pct = round((quoted_price / current_market_price - 1) * 100, 2)
        historical_prices = [price for _, price in weekly_prices]
        historical_prices_sorted = sorted(historical_prices)
        historical_median = statistics.median(historical_prices)
        quote_percentile = round(
            sum(price <= quoted_price for price in historical_prices) / len(historical_prices) * 100, 1
        )
        arrivals_weekly = _weekly_series(market_arrivals)
        arrivals_change_pct = None
        if len(arrivals_weekly) >= 8:
            latest_arrivals = statistics.median(value for _, value in arrivals_weekly[-4:])
            prior_arrivals = statistics.median(value for _, value in arrivals_weekly[-8:-4])
            if prior_arrivals > 0:
                arrivals_change_pct = round((latest_arrivals / prior_arrivals - 1) * 100, 2)
        active_weather_warnings = [
            item for item in weather
            if item["warning"]
            and item["warning"].strip().casefold() not in {
                "none", "normal", "no warning", "nil", "no alert", "no adverse weather",
            }
        ]

        if active_weather_warnings:
            decision = "WAIT"
            reason = "An active IMD warning is present for the origin; review its likely crop and supply impact before accepting the quote."
        elif quote_gap_pct > 3:
            decision = "NEGOTIATE"
            reason = f"The seller asks {quote_gap_pct:.1f}% above the recent {origin_market.title()} mandi median; negotiate toward the local market range."
        elif price_forecast["weekly_change_pct"] <= -0.5 and quote_gap_pct > -3:
            decision = "WAIT"
            reason = f"The recent origin-market trend is falling {abs(price_forecast['weekly_change_pct']):.1f}% per week; the quote is not discounted enough to offset waiting risk."
        elif arrivals_change_pct is not None and arrivals_change_pct >= 20 and quote_gap_pct > -3:
            decision = "WAIT"
            reason = f"Origin-market arrivals are up {arrivals_change_pct:.1f}% versus the prior four weeks; consider waiting for supply pressure to reach prices."
        elif export_change_pct is not None and export_change_pct <= -10 and quote_gap_pct > -1:
            decision = "WAIT"
            reason = "Recent official turmeric exports are falling and the offer is not below the current origin-market benchmark."
        elif price_forecast["weekly_change_pct"] >= 0.5 and quote_gap_pct <= 2:
            decision = "BUY"
            reason = f"The quote is close to the current mandi median while the {horizon_days}-day trend points higher."
        elif quote_gap_pct <= -1:
            decision = "BUY"
            reason = f"The seller's quote is {abs(quote_gap_pct):.1f}% below the recent matched mandi median."
        elif quote_gap_pct <= 1:
            decision = "BUY"
            reason = "The quote is within 1% of the current matched mandi median and no major adverse signal was detected."
        else:
            decision = "NEGOTIATE"
            reason = "The quote is slightly above the current mandi benchmark, without a strong enough rising-price signal to justify paying the premium."

        percentile = lambda fraction: historical_prices_sorted[
            min(len(historical_prices_sorted) - 1, int((len(historical_prices_sorted) - 1) * fraction))
        ]

        sources = [
            _metadata(mandi_csv, "Mandi price and arrivals export", source_urls.get("mandi", ""), len(price_rows)),
            _metadata(weather_csv, "IMD forecast export", source_urls.get("weather", ""), len(weather_rows)),
            _metadata(demand_csv, "Official trade/export export", source_urls.get("demand", ""), len(demand_rows)),
        ]
        return {
            "analysis_id": hashlib.sha256(
                f"{today.isoformat()}:{sources[0]['sha256']}:{sources[1]['sha256']}:{sources[2]['sha256']}".encode()
            ).hexdigest()[:16],
            "commodity": "Turmeric",
            "variety": variety.strip(),
            "origin_market": origin_market.title(),
            "quote_date": quoted_at.isoformat(),
            "quoted_price": round(quoted_price, 2),
            "unit": "INR_PER_QUINTAL",
            "forecast_horizon_days": horizon_days,
            "decision": decision,
            "decision_reason": reason,
            "data_status": "uploaded_source_data",
            "evidence_confidence": "LOW",
            "quote_assessment": {
                "seller_quote": round(quoted_price, 2),
                "current_origin_mandi_median": round(current_market_price, 2),
                "difference_from_mandi_pct": quote_gap_pct,
                "recent_origin_market_range": recent_market_range,
                "unit": "INR_PER_QUINTAL",
            },
            "market_outlook": {
                **price_forecast,
                "change_from_current_pct": forecast_change_pct,
                "current_market_price": round(current_market_price, 2),
                "unit": "INR_PER_QUINTAL",
            },
            "five_year_context": {
                "observations": len(market_prices),
                "weekly_observations": len(weekly_prices),
                "from": oldest.isoformat(),
                "to": newest.isoformat(),
                "median_price": round(historical_median, 2),
                "p10_price": round(percentile(0.10), 2),
                "p90_price": round(percentile(0.90), 2),
                "quote_historical_percentile": quote_percentile,
            },
            "price_history": [
                {"date": observed.isoformat(), "price": round(price, 2)}
                for observed, price in weekly_prices
            ],
            "supply_signal": {
                "arrival_observations": len(market_arrivals),
                "last_four_weeks_change_pct": arrivals_change_pct,
            },
            "weather_forecast_rows": weather,
            "official_export_change_pct_yoy": export_change_pct,
            "active_weather_warnings": [item["warning"] for item in active_weather_warnings],
            "sources": sources,
            "limitations": [
                "Uploaded source files are not independently authenticated; verify their publisher and licence.",
                "The price projection is a simple capped trend baseline, not a validated or backtested prediction model.",
                "Decision thresholds are transparent heuristics, not a guarantee or procurement advice.",
                "National turmeric exports are a demand proxy, not a measure of local consumption.",
                "Weather and export data are context signals; no crop-specific yield or demand model is applied.",
                "Raw CSV files were processed in temporary storage and deleted after this report was generated.",
            ],
        }
