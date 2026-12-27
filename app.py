"""GrainIQ demo API and static web server (Python standard library only)."""

from __future__ import annotations

import hmac
import json
import math
import os
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import mean, pstdev
from urllib.parse import parse_qs, urlparse

from csv_analysis import CsvAnalysisError, analyze_csv_exports
from llm_analysis import LLMAnalysisError, LLMProviderError, analyze_llm_purchase


ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
UNIT = "INR_PER_QUINTAL"
DEMO_MODE = os.environ.get("GRAINIQ_DEMO_MODE", "").strip().lower() in {"1", "true", "yes"}

SOURCE_CATALOG = [
    {
        "id": "mandi",
        "name": "AGMARKNET / data.gov.in",
        "role": "Primary wholesale prices and arrivals",
        "status": "not_connected",
        "url": "https://data.gov.in/",
    },
    {
        "id": "weather",
        "name": "India Meteorological Department",
        "role": "Origin-region observations and forecast",
        "status": "not_connected",
        "url": "https://mausam.imd.gov.in/",
    },
    {
        "id": "spices_board",
        "name": "Spices Board of India",
        "role": "Official spice-sector information and export context",
        "status": "not_connected",
        "url": "https://www.indianspices.com/box2info.html",
    },
    {
        "id": "trade",
        "name": "Ministry of Commerce TradeStat",
        "role": "Official dated trade/export demand proxies",
        "status": "not_connected",
        "url": "https://tradestat.commerce.gov.in/",
    },
    {
        "id": "retail",
        "name": "Department of Consumer Affairs",
        "role": "Supplementary retail benchmark; coverage varies",
        "status": "not_connected",
        "url": "https://fcainfoweb.nic.in/Reports/DB/Dailyprices.aspx",
    },
    {
        "id": "exchange",
        "name": "MCX",
        "role": "Optional exchange price discovery; not government data",
        "status": "not_connected",
        "url": "https://www.mcxindia.com/",
    },
    {
        "id": "ncdex_spot",
        "name": "NCDEX Live Spot",
        "role": "Potential secondary spot-price signal; commodity coverage and data rights unverified",
        "status": "not_connected",
        "url": "https://www.ncdex.com/markets/livespot",
    },
    {
        "id": "indiamart",
        "name": "IndiaMART",
        "role": "Supplier asking-price leads; verify grade, quantity, stock, and validity",
        "status": "not_connected",
        "url": "https://www.indiamart.com/",
    },
    {
        "id": "retail_marketplaces",
        "name": "Amazon / Flipkart",
        "role": "Packaged retail offers; supplementary only, not bulk transaction prices",
        "status": "not_connected",
        "url": "https://www.amazon.in/",
    },
    {
        "id": "google",
        "name": "Google Search / Trends",
        "role": "Discovery and relative search interest; not a historical price series",
        "status": "not_connected",
        "url": "https://trends.google.com/",
    },
    {
        "id": "aggregator",
        "name": "CommodityOnline",
        "role": "Private aggregator; cross-check only, not decision evidence",
        "status": "not_connected",
        "url": "https://www.commodityonline.com/mandiprices",
    },
]

# Deliberately simulated data for the initial UI prototype. Replace with licensed,
# provenance-tracked market observations before making live recommendations.
MARKET_HISTORY = {
    "GUNTUR": [17400, 17550, 17380, 17620, 17750, 17680, 17840, 17900, 17820, 18050, 18100, 18020],
    "WARANGAL": [17100, 17280, 17150, 17320, 17450, 17380, 17500, 17620, 17540, 17700, 17650, 17800],
    "KANPUR": [19000, 19100, 18950, 19200, 19350, 19280, 19400, 19500, 19420, 19600, 19700, 19650],
}
FREIGHT_PER_QUINTAL = {"GUNTUR": 850.0, "WARANGAL": 780.0}
SUPPORTED_HORIZONS = {7, 15, 30}
MIN_MARGIN_RATE = 0.05


class InputError(ValueError):
    """Raised when an analysis request contains invalid input."""


def _forecast(values: list[float], horizon_days: int) -> dict[str, float]:
    """Project the latest level with a bounded linear trend and residual interval."""
    recent = values[-6:]
    x_mean = (len(recent) - 1) / 2
    y_mean = mean(recent)
    denominator = sum((index - x_mean) ** 2 for index in range(len(recent)))
    slope = sum(
        (index - x_mean) * (value - y_mean)
        for index, value in enumerate(recent)
    ) / denominator
    # Do not let a short demo series imply an implausibly large price move.
    weekly_change = max(-0.025, min(0.025, slope / y_mean))
    steps = horizon_days / 7
    estimate = values[-1] * (1 + weekly_change) ** steps
    residuals = [
        value - (y_mean + slope * (index - x_mean))
        for index, value in enumerate(recent)
    ]
    residual_scale = max(pstdev(residuals), y_mean * 0.008)
    interval = residual_scale * math.sqrt(1 + steps) * 1.25
    return {
        "estimate": round(estimate, 2),
        "low": round(max(0, estimate - interval), 2),
        "high": round(estimate + interval, 2),
        "weekly_change_pct": round(weekly_change * 100, 2),
    }


def market_summary(origin: str = "GUNTUR", demo_mode: bool = DEMO_MODE) -> dict:
    if not isinstance(origin, str) or origin not in FREIGHT_PER_QUINTAL:
        raise InputError("Choose Guntur or Warangal as the origin market.")
    if not demo_mode:
        return {
            "commodity": "Turmeric",
            "commodity_id": "TURMERIC",
            "origin_market": origin.title(),
            "destination_market": "Kanpur",
            "unit": UNIT,
            "current_price": None,
            "destination_current_price": None,
            "weekly_change_pct": None,
            "forecasts": {},
            "history": [],
            "destination_history": [],
            "freight_assumption": None,
            "data_status": "sources_not_connected",
            "as_of": None,
            "sources": SOURCE_CATALOG,
            "missing_inputs": [
                "Five years of quality-matched mandi prices and arrivals",
                "Current IMD forecast for the crop-growing origin regions",
                "Official, dated demand/trade indicators",
                "A current, buyer-provided route freight quote",
            ],
        }
    series = MARKET_HISTORY[origin]
    destination_series = MARKET_HISTORY["KANPUR"]
    today = date.today()
    history = [
        {"date": (today - timedelta(days=7 * (len(series) - index - 1))).isoformat(),
         "price": price}
        for index, price in enumerate(series)
    ]
    destination_history = [
        {"date": (today - timedelta(days=7 * (len(destination_series) - index - 1))).isoformat(),
         "price": price}
        for index, price in enumerate(destination_series)
    ]
    return {
        "commodity": "Turmeric",
        "commodity_id": "TURMERIC",
        "origin_market": origin.title(),
        "destination_market": "Kanpur",
        "unit": UNIT,
        "current_price": series[-1],
        "destination_current_price": destination_series[-1],
        "weekly_change_pct": round((series[-1] / series[-2] - 1) * 100, 2),
        "forecasts": {
            str(horizon): _forecast(series, horizon)
            for horizon in sorted(SUPPORTED_HORIZONS)
        },
        "history": history,
        "destination_history": destination_history,
        "freight_assumption": FREIGHT_PER_QUINTAL[origin],
        "data_status": "simulated_demo",
        "as_of": today.isoformat(),
        "sources": SOURCE_CATALOG,
    }


def analyze_purchase(payload: dict, demo_mode: bool = DEMO_MODE) -> dict:
    if not isinstance(payload, dict):
        raise InputError("Request body must be a JSON object.")
    origin = payload.get("origin_market_id", "GUNTUR")
    if not isinstance(origin, str) or origin not in FREIGHT_PER_QUINTAL:
        raise InputError("Choose Guntur or Warangal as the origin market.")
    if payload.get("commodity_id", "TURMERIC") != "TURMERIC":
        raise InputError("The demo currently supports turmeric only.")
    if payload.get("destination_market_id", "KANPUR") != "KANPUR":
        raise InputError("The demo currently supports Kanpur as the destination.")
    if payload.get("unit", UNIT) != UNIT:
        raise InputError("Prices must use INR per quintal.")
    try:
        raw_quote = payload["quoted_price"]
        raw_horizon = payload.get("forecast_horizon_days", 7)
    except KeyError as error:
        raise InputError("Enter a valid quoted price, forecast horizon, and freight.") from error
    if (
        isinstance(raw_quote, bool)
        or not isinstance(raw_quote, (int, float))
        or isinstance(raw_horizon, bool)
        or not isinstance(raw_horizon, int)
    ):
        raise InputError("Quoted price must be a number and forecast horizon must be a whole number.")
    quote = float(raw_quote)
    horizon = raw_horizon
    if not math.isfinite(quote) or quote <= 0:
        raise InputError("Quoted price must be positive.")
    if horizon not in SUPPORTED_HORIZONS:
        raise InputError("Forecast horizon must be 7, 15, or 30 days.")

    if not demo_mode:
        return {
            "analysis_id": None,
            "commodity": "Turmeric",
            "origin_market": origin.title(),
            "destination_market": "Kanpur",
            "quoted_price": round(quote, 2),
            "unit": UNIT,
            "forecast_horizon_days": horizon,
            "decision": "INSUFFICIENT_EVIDENCE",
            "decision_reason": "No live, verified market, weather, and demand data is connected. No buy/hold recommendation was calculated.",
            "fair_buying_range": None,
            "destination_price_forecast": None,
            "origin_price_forecast": None,
            "freight_per_quintal": None,
            "landed_cost_estimate": None,
            "expected_margin_per_quintal": None,
            "minimum_margin_buffer": None,
            "confidence": {"data": "unavailable", "forecast": "unavailable", "decision": "unavailable"},
            "sources": SOURCE_CATALOG,
            "missing_inputs": [
                "Five years of quality-matched mandi prices and arrivals",
                "Current IMD forecast for the crop-growing origin regions",
                "Official, dated demand/trade indicators",
                "A current, buyer-provided route freight quote",
            ],
            "data_status": "sources_not_connected",
        }

    raw_freight = payload.get("freight_per_quintal")
    if raw_freight is None:
        raw_freight = FREIGHT_PER_QUINTAL[origin]
    if isinstance(raw_freight, bool) or not isinstance(raw_freight, (int, float)):
        raise InputError("Freight must be a number.")
    freight = float(raw_freight)
    if not math.isfinite(freight) or freight < 0:
        raise InputError("Freight cannot be negative.")

    destination = _forecast(MARKET_HISTORY["KANPUR"], horizon)
    origin_forecast = _forecast(MARKET_HISTORY[origin], horizon)
    landed_cost = quote + freight
    expected_margin = destination["estimate"] - landed_cost
    min_margin = destination["estimate"] * MIN_MARGIN_RATE
    fair_buying_max = max(0, destination["estimate"] - freight - min_margin)
    fair_buying_low = max(0, destination["low"] - freight - min_margin)
    fair_buying_high = max(0, destination["estimate"] - freight - min_margin)

    if expected_margin <= 0:
        decision = "AVOID"
        reason = "The quoted price plus estimated freight exceeds the demo destination-price estimate."
    elif quote > fair_buying_max:
        decision = "NEGOTIATE"
        reason = "The quote is above the illustrative buying ceiling after the configured 5% margin buffer."
    elif origin_forecast["weekly_change_pct"] < -0.5:
        decision = "WAIT"
        reason = "The demo origin-price trend is falling; reassess with current, verified market data."
    else:
        decision = "BUY"
        reason = "The quote is within the illustrative buying range and clears the configured margin buffer."

    return {
        "analysis_id": "demo-analysis",
        "commodity": "Turmeric",
        "origin_market": origin.title(),
        "destination_market": "Kanpur",
        "quoted_price": round(quote, 2),
        "unit": UNIT,
        "forecast_horizon_days": horizon,
        "decision": decision,
        "decision_reason": reason,
        "fair_buying_range": {
            "low": round(fair_buying_low, 2),
            "high": round(fair_buying_high, 2),
            "currency": "INR",
            "unit": "quintal",
        },
        "destination_price_forecast": destination,
        "origin_price_forecast": origin_forecast,
        "freight_per_quintal": round(freight, 2),
        "landed_cost_estimate": round(landed_cost, 2),
        "expected_margin_per_quintal": round(expected_margin, 2),
        "minimum_margin_buffer": round(min_margin, 2),
        "confidence": {"data": "low", "forecast": "low", "decision": "low"},
        "assumptions": [
            "All market prices are simulated demo values, not live mandi observations.",
            "Freight is an illustrative route estimate and excludes taxes, handling, financing, storage, and quality adjustments.",
            "The 5% minimum margin buffer is a demo rule, not a validated commercial threshold.",
            "Forecasts use a simple trend baseline and are not backtested.",
        ],
        "limitations": [
            "Do not use this demo output to make a real purchase decision.",
            "No live data feed, verified evidence, grade adjustment, or historical model validation is connected.",
        ],
        "data_status": "simulated_demo",
    }


class GrainIQHandler(BaseHTTPRequestHandler):
    def _send_json(self, status: int, body: dict) -> None:
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _send_file(self, filename: str) -> None:
        path = WEB_ROOT / filename
        if not path.is_file():
            self.send_error(404)
            return
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".csv": "text/csv; charset=utf-8",
        }.get(path.suffix, "application/octet-stream")
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/healthz":
            self._send_json(200, {
                "status": "ok",
                "llm_provider": os.environ.get("GRAINIQ_LLM_PROVIDER", "ollama"),
            })
            return
        if parsed.path == "/api/v1/market-summary":
            origin = parse_qs(parsed.query).get("origin_market_id", ["GUNTUR"])[0].upper()
            try:
                self._send_json(200, market_summary(origin))
            except InputError as error:
                self._send_json(400, {"error": str(error)})
            return
        files = {"/": "index.html", "/styles.css": "styles.css", "/app.js": "app.js"}
        template_files = {
            "/templates/mandi.csv": "templates/mandi.csv",
            "/templates/weather.csv": "templates/weather.csv",
            "/templates/demand.csv": "templates/demand.csv",
        }
        filename = files.get(parsed.path) or template_files.get(parsed.path)
        if filename:
            self._send_file(filename)
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path not in {
            "/api/v1/purchase-analyses",
            "/api/v1/purchase-analyses/from-csv",
            "/api/v1/purchase-analyses/llm",
        }:
            self.send_error(404)
            return
        if os.environ.get("GRAINIQ_REQUIRE_AUTH", "").strip().lower() in {"1", "true", "yes"}:
            expected_token = os.environ.get("GRAINIQ_ACCESS_TOKEN", "")
            if len(expected_token) < 32:
                self._send_json(503, {
                    "error": "Invite-code authentication is required but GRAINIQ_ACCESS_TOKEN is not configured with at least 32 characters."
                })
                return
            scheme, separator, provided_token = self.headers.get("Authorization", "").partition(" ")
            if (
                scheme.lower() != "bearer"
                or not separator
                or not hmac.compare_digest(provided_token, expected_token)
            ):
                self._send_json(401, {"error": "A valid invite code is required."})
                return
        try:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError as error:
                raise InputError("Request body must have a valid Content-Length header.") from error
            max_length = 16 * 1024 * 1024
            if length <= 0 or length > max_length:
                raise InputError("Request body must be between 1 byte and 16 MB.")
            payload = json.loads(self.rfile.read(length))
            if path.endswith("/llm"):
                try:
                    self._send_json(200, analyze_llm_purchase(payload))
                except LLMProviderError as error:
                    self._send_json(503, {"error": str(error)})
                except LLMAnalysisError as error:
                    self._send_json(400, {"error": str(error)})
            elif path.endswith("/from-csv"):
                if not isinstance(payload, dict):
                    raise InputError("Request body must be a JSON object.")
                raw_quote = payload.get("quoted_price")
                horizon = payload.get("forecast_horizon_days", 7)
                if (
                    isinstance(raw_quote, bool)
                    or not isinstance(raw_quote, (int, float))
                    or isinstance(horizon, bool)
                    or not isinstance(horizon, int)
                ):
                    raise InputError("Quote must be a number and horizon must be a whole number.")
                source_urls = payload.get("source_urls", {})
                if not isinstance(source_urls, dict):
                    raise InputError("Source references must be a JSON object.")
                try:
                    result = analyze_csv_exports(
                        mandi_csv=payload.get("mandi_csv", ""),
                        weather_csv=payload.get("weather_csv", ""),
                        demand_csv=payload.get("demand_csv", ""),
                        origin_market=payload.get("origin_market", ""),
                        variety=payload.get("variety", ""),
                        quoted_price=float(raw_quote),
                        quote_date=payload.get("quote_date", ""),
                        horizon_days=horizon,
                        source_urls=source_urls,
                    )
                except CsvAnalysisError as error:
                    self._send_json(422, {"error": str(error)})
                    return
                except (TypeError, ValueError) as error:
                    raise InputError("Enter a valid quote, quote date, market, variety, and forecast horizon.") from error
                self._send_json(200, result)
            else:
                self._send_json(200, analyze_purchase(payload))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "Request body must contain valid JSON."})
        except InputError as error:
            self._send_json(400, {"error": str(error)})

    def log_message(self, fmt: str, *args) -> None:
        print(f"{self.address_string()} - {fmt % args}")


def main() -> None:
    auth_required = os.environ.get("GRAINIQ_REQUIRE_AUTH", "").strip().lower() in {"1", "true", "yes"}
    if auth_required and len(os.environ.get("GRAINIQ_ACCESS_TOKEN", "")) < 32:
        raise RuntimeError("GRAINIQ_ACCESS_TOKEN must contain at least 32 characters when authentication is enabled.")
    host = os.environ.get("GRAINIQ_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"GrainIQ demo running at http://{host}:{port}")
    ThreadingHTTPServer((host, port), GrainIQHandler).serve_forever()


if __name__ == "__main__":
    main()
