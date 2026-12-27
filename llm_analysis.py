"""LLM-generated, explicitly unverified price estimates for GrainIQ."""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen


MARKETS = {
    "GUNTUR": {"name": "Guntur", "latitude": 16.3067, "longitude": 80.4365},
    "WARANGAL": {"name": "Warangal", "latitude": 17.9689, "longitude": 79.5941},
}
DESTINATION = {"id": "KANPUR", "name": "Kanpur"}
PROVIDERS = {"ollama", "openai", "anthropic", "gemini"}
UNIT = "INR_PER_QUINTAL"
DISCLAIMER = (
    "Prices and historical comparables are LLM-generated estimates, not verified "
    "market records. Search links do not prove that each estimate is accurate. "
    "Prices may vary by source, variety, quality, quantity, timing, and location. "
    "Do not use this report as the sole basis for a purchase."
)
REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "historical_comparables": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "year": {"type": "integer"},
                    "source_price_estimate": {"type": "number"},
                    "destination_price_estimate": {"type": "number"},
                },
                "required": [
                    "year",
                    "source_price_estimate",
                    "destination_price_estimate",
                ],
                "additionalProperties": False,
            },
        },
        "source_price_estimate": {"type": "number"},
        "destination_price_estimate": {"type": "number"},
        "weather_assessment": {
            "type": "object",
            "properties": {
                "classification": {
                    "type": "string",
                    "enum": ["supportive", "adverse", "uncertain"],
                },
                "summary": {"type": "string"},
                "decision_impact": {"type": "string"},
            },
            "required": ["classification", "summary", "decision_impact"],
            "additionalProperties": False,
        },
        "recommendation": {
            "type": "string",
            "enum": ["BUY", "NEGOTIATE", "NO_BUY"],
        },
        "reason": {"type": "string"},
    },
    "required": [
        "historical_comparables",
        "source_price_estimate",
        "destination_price_estimate",
        "weather_assessment",
        "recommendation",
        "reason",
    ],
    "additionalProperties": False,
}


class LLMAnalysisError(ValueError):
    """Raised when an LLM or its response cannot support an analysis."""


class LLMProviderError(LLMAnalysisError):
    """Raised when the configured model is unavailable or returns unusable output."""


def _http_error_message(error: HTTPError) -> str | None:
    try:
        payload = json.loads(error.read().decode("utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    provider_error = payload.get("error") if isinstance(payload, dict) else None
    message = provider_error.get("message") if isinstance(provider_error, dict) else None
    if not isinstance(message, str) or not message:
        return None
    for key_name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        secret = os.environ.get(key_name)
        if secret:
            message = message.replace(secret, "[redacted]")
    return message[:300]


def _http_json(url: str, payload: dict, headers: dict[str, str]) -> dict:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urlopen(request, timeout=45) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        guidance = {
            400: "Check the selected model and provider request settings.",
            401: "The API key was rejected; check that it is current and copied correctly.",
            403: "Access was denied; check API key restrictions and project permissions.",
            404: "The configured model or API endpoint was not found.",
            429: "The provider quota or rate limit was exceeded.",
        }.get(error.code, "Check provider status and retry.")
        provider_message = _http_error_message(error)
        detail = f" Provider detail: {provider_message}" if provider_message else ""
        raise LLMProviderError(
            f"The configured LLM provider returned HTTP {error.code}. {guidance}{detail}"
        ) from error
    except (URLError, TimeoutError) as error:
        raise LLMProviderError(
            "The configured LLM provider could not be reached (network error or timeout)."
        ) from error
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise LLMProviderError("The LLM provider returned an invalid JSON response.") from error
    if not isinstance(result, dict):
        raise LLMProviderError("The LLM provider returned an invalid response.")
    return result


def _interaction_text_and_sources(result: dict) -> tuple[str | None, list[dict[str, str]]]:
    steps = result.get("steps")
    if not isinstance(steps, list):
        return None, []
    text_parts = []
    sources = []
    seen_urls = set()
    for step in steps:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        content = step.get("content")
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict):
                continue
            text = part.get("text")
            if isinstance(text, str):
                text_parts.append(text)
            annotations = part.get("annotations")
            for annotation in annotations if isinstance(annotations, list) else []:
                if not isinstance(annotation, dict) or annotation.get("type") != "url_citation":
                    continue
                uri = annotation.get("url")
                parsed = urlparse(uri) if isinstance(uri, str) else None
                if parsed and parsed.scheme == "https" and parsed.hostname and uri not in seen_urls:
                    title = annotation.get("title")
                    sources.append({
                        "title": title if isinstance(title, str) and title else parsed.hostname,
                        "url": uri,
                    })
                    seen_urls.add(uri)
    return "".join(text_parts), sources


def _openai_text_and_sources(result: dict) -> tuple[str | None, list[dict[str, str]]]:
    output = result.get("output")
    if not isinstance(output, list):
        return None, []
    text_parts = []
    sources = []
    seen_urls = set()
    for item in output:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        content = item.get("content")
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict) or part.get("type") != "output_text":
                continue
            text = part.get("text")
            if isinstance(text, str):
                text_parts.append(text)
            annotations = part.get("annotations")
            for annotation in annotations if isinstance(annotations, list) else []:
                if not isinstance(annotation, dict) or annotation.get("type") != "url_citation":
                    continue
                uri = annotation.get("url")
                parsed = urlparse(uri) if isinstance(uri, str) else None
                if parsed and parsed.scheme == "https" and parsed.hostname and uri not in seen_urls:
                    title = annotation.get("title")
                    sources.append({
                        "title": title if isinstance(title, str) and title else parsed.hostname,
                        "url": uri,
                    })
                    seen_urls.add(uri)
    return "".join(text_parts), sources


def _generate_with_provider(prompt: str) -> tuple[str, str, str, list[dict[str, str]]]:
    provider = os.environ.get("GRAINIQ_LLM_PROVIDER", "openai").strip().lower()
    if provider == "auto":
        configured_providers = [
            candidate
            for candidate, key_name in (
                ("openai", "OPENAI_API_KEY"),
                ("gemini", "GEMINI_API_KEY"),
                ("anthropic", "ANTHROPIC_API_KEY"),
            )
            if os.environ.get(key_name)
        ]
        if len(configured_providers) > 1:
            raise LLMProviderError(
                "Multiple hosted LLM keys are configured. Set GRAINIQ_LLM_PROVIDER explicitly."
            )
        provider = configured_providers[0] if configured_providers else "ollama"
    if provider not in PROVIDERS:
        raise LLMProviderError(
            "GRAINIQ_LLM_PROVIDER must be auto, ollama, openai, anthropic, or gemini."
        )

    grounding_sources = []
    if provider == "ollama":
        model = os.environ.get("GRAINIQ_OLLAMA_MODEL", "llama3.1:8b")
        endpoint = os.environ.get("GRAINIQ_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        try:
            result = _http_json(
                f"{endpoint}/api/chat",
                {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "format": "json",
                    "stream": False,
                },
                {},
            )
        except LLMProviderError as error:
            raise LLMProviderError(
                "Cannot reach Ollama. Start Ollama and download the configured model."
            ) from error
        message = result.get("message")
        content = message.get("content") if isinstance(message, dict) else None
    elif provider == "openai":
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise LLMProviderError("Set OPENAI_API_KEY to use the OpenAI provider.")
        model = os.environ.get("GRAINIQ_OPENAI_MODEL", "gpt-4.1-mini")
        result = _http_json(
            os.environ.get("GRAINIQ_OPENAI_URL", "https://api.openai.com/v1/responses"),
            {
                "model": model,
                "input": prompt,
                "tools": [{"type": "web_search"}],
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "grainiq_purchase_analysis",
                        "strict": True,
                        "schema": REPORT_SCHEMA,
                    },
                },
            },
            {"Authorization": f"Bearer {key}"},
        )
        content, grounding_sources = _openai_text_and_sources(result)
    elif provider == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise LLMProviderError("Set ANTHROPIC_API_KEY to use the Anthropic provider.")
        model = os.environ.get("GRAINIQ_ANTHROPIC_MODEL", "claude-3-5-haiku-latest")
        result = _http_json(
            os.environ.get("GRAINIQ_ANTHROPIC_URL", "https://api.anthropic.com/v1/messages"),
            {
                "model": model,
                "max_tokens": 1400,
                "messages": [{"role": "user", "content": prompt}],
            },
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
        )
        content = "".join(
            item.get("text", "")
            for item in result.get("content", [])
            if isinstance(item, dict) and item.get("type") == "text"
        )
    else:
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise LLMProviderError("Set GEMINI_API_KEY to use the Google Gemini provider.")
        model = os.environ.get("GRAINIQ_GEMINI_MODEL", "gemini-3.5-flash-lite")
        endpoint = os.environ.get(
            "GRAINIQ_GEMINI_URL",
            "https://generativelanguage.googleapis.com/v1/interactions",
        )
        result = _http_json(
            endpoint,
            {
                "model": model,
                "input": prompt,
                "response_format": {
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": REPORT_SCHEMA,
                },
                "tools": [{"type": "google_search"}],
            },
            {"x-goog-api-key": key, "Api-Revision": "2026-05-20"},
        )
        content, grounding_sources = _interaction_text_and_sources(result)

    if not isinstance(content, str) or not content.strip():
        raise LLMProviderError("The LLM provider returned no analysis.")
    return provider, model, content, grounding_sources


def _fetch_weather(origin_market: str) -> dict:
    market = MARKETS[origin_market]
    query = urlencode({
        "latitude": market["latitude"],
        "longitude": market["longitude"],
        "daily": "precipitation_sum,temperature_2m_min,temperature_2m_max",
        "timezone": "Asia/Kolkata",
        "forecast_days": 7,
    })
    request = Request(
        f"https://api.open-meteo.com/v1/forecast?{query}",
        headers={"User-Agent": "GrainIQ/1.0"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise LLMAnalysisError("Open-Meteo weather data is currently unavailable.") from error

    if not isinstance(result, dict):
        raise LLMAnalysisError("Open-Meteo returned an invalid response.")
    daily = result.get("daily")
    if not isinstance(daily, dict):
        raise LLMAnalysisError("Open-Meteo returned no daily forecast.")
    dates = daily.get("time")
    rainfall = daily.get("precipitation_sum")
    minimums = daily.get("temperature_2m_min")
    maximums = daily.get("temperature_2m_max")
    if not all(isinstance(values, list) for values in (dates, rainfall, minimums, maximums)):
        raise LLMAnalysisError("Open-Meteo returned an incomplete daily forecast.")
    if not dates or not (len(dates) == len(rainfall) == len(minimums) == len(maximums)):
        raise LLMAnalysisError("Open-Meteo returned mismatched forecast values.")
    forecast = []
    for day, rain, minimum, maximum in zip(dates, rainfall, minimums, maximums):
        if not isinstance(day, str):
            raise LLMAnalysisError("Open-Meteo returned an invalid forecast date.")
        if not all(not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
                   for value in (rain, minimum, maximum)):
            raise LLMAnalysisError("Open-Meteo returned an invalid forecast value.")
        forecast.append({
            "date": day,
            "precipitation_mm": rain,
            "minimum_temperature_c": minimum,
            "maximum_temperature_c": maximum,
        })
    return {
        "provider": "Open-Meteo",
        "official_imd": False,
        "location": market["name"],
        "forecast": forecast,
        "source_url": "https://open-meteo.com/",
    }


def _make_prompt(
    *,
    origin_market: str,
    commodity: str,
    quote_date: date,
    landed_quote: float,
    weather: dict | None,
) -> str:
    comparison_years = list(range(quote_date.year - 5, quote_date.year))
    return f"""You are assisting a wholesale buyer evaluating a turmeric purchase.

Return only one JSON object. The request is for {commodity}, source market
{MARKETS[origin_market]['name']}, destination market {DESTINATION['name']},
deal date {quote_date.isoformat()}, and a supplier quote of INR {landed_quote:.2f}
per quintal already delivered to the destination (landed price; do not add freight).

Estimate the source and destination mandi prices for the same month/day in each
of these previous five years: {comparison_years}. Also estimate source and
destination prices for the deal date. When web search is available, search for
dated market records and prefer official AGMARKNET/data.gov.in or mandi sources.
Do not treat snippets or unrelated market prices as evidence. Never claim that a
price is verified; if a value cannot be supported or reasonably estimated,
return null for that value. If search is unavailable, make no claim that you
retrieved records and treat every price as a model estimate.

Use the supplied source-market forecast as weather context. Do not call this an
official IMD forecast, infer crop damage from ordinary weather, or claim crop
suitability without evidence. Mark weather risk as "uncertain" if the forecast
does not support a defensible turmeric-specific assessment. Explain whether the
weather context materially changes the recommendation.

Choose exactly one recommendation: BUY, NEGOTIATE, or NO_BUY. Treat the quoted
price as landed at Kanpur. Consider the model-estimated destination price, the
five-year same-date context, and weather risk. Give a short, cautious reason.

JSON shape:
{{
  "historical_comparables": [
    {{"year": {comparison_years[0]}, "source_price_estimate": 0, "destination_price_estimate": 0}}
  ],
  "source_price_estimate": 0,
  "destination_price_estimate": 0,
  "weather_assessment": {{
    "classification": "supportive|adverse|uncertain",
    "summary": "short explanation",
    "decision_impact": "short explanation"
  }},
  "recommendation": "BUY|NEGOTIATE|NO_BUY",
  "reason": "short explanation"
}}

Use exactly these previous years: {comparison_years}. All non-null prices must
be positive INR per quintal. If weather forecast is absent, classification must
be uncertain and the decision impact must say weather was unavailable.

Source-market forecast JSON (may be null):
{json.dumps(weather, ensure_ascii=True)}
"""


def _parse_model_report(content: str, expected_years: list[int]) -> dict:
    try:
        report = json.loads(content)
    except json.JSONDecodeError as error:
        raise LLMProviderError("The LLM response was not valid JSON.") from error
    if not isinstance(report, dict):
        raise LLMProviderError("The LLM response must be a JSON object.")

    comparables = report.get("historical_comparables")
    if not isinstance(comparables, list) or len(comparables) != 5:
        raise LLMProviderError("The LLM must return five same-date historical estimates.")
    checked_comparables = []
    for expected_year, item in zip(expected_years, comparables):
        if not isinstance(item, dict) or item.get("year") != expected_year:
            raise LLMProviderError("The LLM returned historical estimates for unexpected years.")
        checked = {"year": expected_year}
        for key in ("source_price_estimate", "destination_price_estimate"):
            checked[key] = _positive_estimate(item.get(key), f"historical {key}")
        checked_comparables.append(checked)

    source_estimate = _positive_estimate(report.get("source_price_estimate"), "source price")
    destination_estimate = _positive_estimate(
        report.get("destination_price_estimate"), "destination price"
    )
    assessment = report.get("weather_assessment")
    if not isinstance(assessment, dict):
        raise LLMProviderError("The LLM response is missing its weather assessment.")
    classification = assessment.get("classification")
    if classification not in {"supportive", "adverse", "uncertain"}:
        raise LLMProviderError("The LLM returned an invalid weather classification.")
    recommendation = report.get("recommendation")
    if recommendation not in {"BUY", "NEGOTIATE", "NO_BUY"}:
        raise LLMProviderError("The LLM returned an invalid purchase recommendation.")
    reason = report.get("reason")
    summary = assessment.get("summary")
    decision_impact = assessment.get("decision_impact")
    if not all(isinstance(value, str) and value.strip()
               for value in (reason, summary, decision_impact)):
        raise LLMProviderError("The LLM response is missing an explanation.")
    return {
        "historical_comparables": checked_comparables,
        "source_price_estimate": source_estimate,
        "destination_price_estimate": destination_estimate,
        "weather_assessment": {
            "classification": classification,
            "summary": summary.strip(),
            "decision_impact": decision_impact.strip(),
        },
        "recommendation": recommendation,
        "reason": reason.strip(),
    }


def _positive_estimate(value: object, label: str) -> float:
    if value is None:
        raise LLMProviderError(f"The LLM did not return a {label} estimate.")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LLMProviderError(f"The LLM returned an invalid {label} estimate.")
    if not math.isfinite(value) or value <= 0:
        raise LLMProviderError(f"The LLM returned an invalid {label} estimate.")
    return round(float(value), 2)


def analyze_llm_purchase(
    payload: dict,
    *,
    model_generator=None,
    weather_fetcher=None,
    today: date | None = None,
) -> dict:
    """Generate and validate an explicitly unverified estimate-based recommendation."""
    if not isinstance(payload, dict):
        raise LLMAnalysisError("Request body must be a JSON object.")
    origin = payload.get("origin_market_id", "GUNTUR")
    if not isinstance(origin, str) or origin not in MARKETS:
        raise LLMAnalysisError("Choose Guntur or Warangal as the origin market.")
    destination = payload.get("destination_market_id", "KANPUR")
    if destination != DESTINATION["id"]:
        raise LLMAnalysisError("The current release supports Kanpur as the destination.")
    if payload.get("commodity_id", "TURMERIC") != "TURMERIC":
        raise LLMAnalysisError("The current release supports turmeric only.")
    raw_quote = payload.get("quoted_price")
    if isinstance(raw_quote, bool) or not isinstance(raw_quote, (int, float)):
        raise LLMAnalysisError("Enter a positive landed price in INR per quintal.")
    quote = float(raw_quote)
    if not math.isfinite(quote) or quote <= 0:
        raise LLMAnalysisError("Enter a positive landed price in INR per quintal.")

    today = today or date.today()
    raw_date = payload.get("quote_date", today.isoformat())
    if not isinstance(raw_date, str):
        raise LLMAnalysisError("Deal date must use YYYY-MM-DD.")
    try:
        quote_date = date.fromisoformat(raw_date)
    except ValueError as error:
        raise LLMAnalysisError("Deal date must use YYYY-MM-DD.") from error
    if quote_date > today or (today - quote_date).days > 3:
        raise LLMAnalysisError("Deal date must be today or within the past 3 days.")

    weather = None
    weather_error = None
    try:
        weather = (weather_fetcher or _fetch_weather)(origin)
    except LLMAnalysisError as error:
        weather_error = str(error)

    prompt = _make_prompt(
        origin_market=origin,
        commodity="Turmeric",
        quote_date=quote_date,
        landed_quote=quote,
        weather=weather,
    )
    generated = (model_generator or _generate_with_provider)(prompt)
    if not isinstance(generated, tuple) or len(generated) not in {3, 4}:
        raise LLMProviderError("The configured LLM provider returned an invalid result.")
    provider, model, content = generated[:3]
    grounding_sources = generated[3] if len(generated) == 4 else []
    if not isinstance(grounding_sources, list):
        raise LLMProviderError("The LLM provider returned invalid search-source metadata.")
    if provider in {"openai", "gemini"} and not grounding_sources:
        provider_name = "OpenAI" if provider == "openai" else "Gemini"
        raise LLMProviderError(
            f"{provider_name} returned no web-search sources. No recommendation was produced."
        )
    expected_years = list(range(quote_date.year - 5, quote_date.year))
    with tempfile.TemporaryDirectory(prefix="grainiq-llm-analysis-") as temporary_dir:
        temp_root = Path(temporary_dir)
        report_path = temp_root / "estimate.json"
        report_path.write_text(content, encoding="utf-8")
        report = _parse_model_report(report_path.read_text(encoding="utf-8"), expected_years)

    if weather is None:
        report["weather_assessment"] = {
            "classification": "uncertain",
            "summary": "Weather data was unavailable, so crop weather conditions could not be assessed.",
            "decision_impact": "No weather-based adjustment was made.",
        }
        report["reason"] += " Weather data was unavailable, so no weather-based adjustment was possible."
    search_grounded = provider in {"openai", "gemini"} and bool(grounding_sources)
    analysis_id = hashlib.sha256(
        f"{quote_date.isoformat()}:{origin}:{quote:.2f}:{provider}:{model}".encode()
    ).hexdigest()[:16]
    return {
        "analysis_id": analysis_id,
        "commodity": "Turmeric",
        "origin_market": MARKETS[origin]["name"],
        "destination_market": DESTINATION["name"],
        "quote_date": quote_date.isoformat(),
        "quoted_price": round(quote, 2),
        "unit": UNIT,
        "quote_basis": "landed_at_destination",
        "decision": report["recommendation"],
        "decision_reason": report["reason"],
        "source_price_estimate": report["source_price_estimate"],
        "destination_price_estimate": report["destination_price_estimate"],
        "historical_comparables": report["historical_comparables"],
        "weather": {
            "status": "available" if weather else "unavailable",
            "forecast": weather,
            "error": weather_error,
            "assessment": report["weather_assessment"],
        },
        "llm": {"provider": provider, "model": model},
        "grounding_sources": grounding_sources,
        "data_status": (
            "search_grounded_llm_estimates" if search_grounded else "llm_estimates_unverified"
        ),
        "history_status": (
            "search_grounded_estimates_not_verified"
            if search_grounded else "llm_estimated_not_retrieved"
        ),
        "confidence": "very_low",
        "disclaimer": DISCLAIMER,
        "limitations": [
            "The LLM may invent plausible-looking historical prices; these are estimates, not five years of fetched records.",
            "Open-Meteo is a non-IMD forecast source and is not a crop-yield or crop-suitability model.",
            "The recommendation is unvalidated and must not be the sole basis for a wholesale purchase.",
        ],
    }
