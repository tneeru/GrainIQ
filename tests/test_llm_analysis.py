import io
import json
import os
import unittest
from contextlib import nullcontext
from datetime import date
from urllib.error import HTTPError
from unittest.mock import patch

import llm_analysis
from llm_analysis import LLMAnalysisError, analyze_llm_purchase


TODAY = date(2026, 12, 27)


def model_response():
    return {
        "historical_comparables": [
            {
                "year": year,
                "source_price_estimate": 18000 + year - 2021,
                "destination_price_estimate": 20500 + year - 2021,
            }
            for year in range(2021, 2026)
        ],
        "source_price_estimate": 19000,
        "destination_price_estimate": 21500,
        "weather_assessment": {
            "classification": "adverse",
            "summary": "Some rainfall risk.",
            "decision_impact": "Potential supply pressure.",
        },
        "recommendation": "NEGOTIATE",
        "reason": "The landed quote is close to the destination estimate.",
    }


class LlmAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "origin_market_id": "GUNTUR",
            "destination_market_id": "KANPUR",
            "commodity_id": "TURMERIC",
            "quote_date": TODAY.isoformat(),
            "quoted_price": 21000,
        }

    def test_returns_unverified_five_year_comparison_and_landed_basis(self):
        response = json.dumps(model_response())

        def generate(prompt):
            self.assertIn("already delivered to the destination", prompt)
            self.assertIn("[2021, 2022, 2023, 2024, 2025]", prompt)
            return "ollama", "test-model", response

        weather = {
            "provider": "Open-Meteo",
            "official_imd": False,
            "location": "Guntur",
            "forecast": [],
        }
        report = analyze_llm_purchase(
            self.payload,
            model_generator=generate,
            weather_fetcher=lambda _origin: weather,
            today=TODAY,
        )

        self.assertEqual(report["decision"], "NEGOTIATE")
        self.assertEqual(report["quote_basis"], "landed_at_destination")
        self.assertEqual(len(report["historical_comparables"]), 5)
        self.assertEqual(report["weather"]["status"], "available")
        self.assertEqual(report["data_status"], "llm_estimates_unverified")
        self.assertIn("not verified market records", report["disclaimer"])

    def test_unavailable_weather_is_not_invented_by_model(self):
        def unavailable(_origin):
            raise LLMAnalysisError("weather offline")

        report = analyze_llm_purchase(
            self.payload,
            model_generator=lambda _prompt: ("ollama", "test-model", json.dumps(model_response())),
            weather_fetcher=unavailable,
            today=TODAY,
        )

        self.assertEqual(report["weather"]["status"], "unavailable")
        self.assertEqual(report["weather"]["assessment"]["classification"], "uncertain")
        self.assertIn("No weather-based adjustment", report["weather"]["assessment"]["decision_impact"])

    def test_rejects_unknown_market_and_invalid_model_years(self):
        with self.assertRaisesRegex(LLMAnalysisError, "Choose Guntur or Warangal"):
            analyze_llm_purchase(
                {**self.payload, "origin_market_id": "UNKNOWN"},
                model_generator=lambda _prompt: self.fail("model must not be called"),
                weather_fetcher=lambda _origin: None,
                today=TODAY,
            )

        bad_report = model_response()
        bad_report["historical_comparables"][0]["year"] = 2020
        with self.assertRaisesRegex(LLMAnalysisError, "unexpected years"):
            analyze_llm_purchase(
                self.payload,
                model_generator=lambda _prompt: ("ollama", "test-model", json.dumps(bad_report)),
                weather_fetcher=lambda _origin: None,
                today=TODAY,
            )

    def test_rejects_missing_current_market_estimate(self):
        bad_report = model_response()
        bad_report["destination_price_estimate"] = None
        with self.assertRaisesRegex(LLMAnalysisError, "did not return a destination price"):
            analyze_llm_purchase(
                self.payload,
                model_generator=lambda _prompt: ("ollama", "test-model", json.dumps(bad_report)),
                weather_fetcher=lambda _origin: None,
                today=TODAY,
            )

    def test_supports_each_configured_llm_provider(self):
        provider_responses = {
            "ollama": {"message": {"content": "{}"}},
            "openai": {
                "output": [{
                    "type": "message",
                    "content": [{
                        "type": "output_text",
                        "text": "{}",
                        "annotations": [{
                            "type": "url_citation",
                            "url": "https://data.gov.in/market-prices",
                            "title": "Mandi data",
                        }],
                    }],
                }]
            },
            "anthropic": {"content": [{"type": "text", "text": "{}"}]},
            "gemini": {
                "steps": [{
                    "type": "model_output",
                    "content": [{
                        "type": "text",
                        "text": "{}",
                        "annotations": [{
                            "type": "url_citation",
                            "url": "https://data.gov.in/market-prices",
                            "title": "Mandi data",
                        }],
                    }],
                }]
            },
        }
        env_by_provider = {
            "ollama": {},
            "openai": {"OPENAI_API_KEY": "test"},
            "anthropic": {"ANTHROPIC_API_KEY": "test"},
            "gemini": {"GEMINI_API_KEY": "test"},
        }

        for provider, response in provider_responses.items():
            with self.subTest(provider=provider):
                environment = {
                    "GRAINIQ_LLM_PROVIDER": provider,
                    **env_by_provider[provider],
                }
                with patch.dict(os.environ, environment, clear=True):
                    with patch.object(llm_analysis, "_http_json", return_value=response) as request:
                        actual_provider, _model, content, sources = llm_analysis._generate_with_provider("prompt")
                self.assertEqual(actual_provider, provider)
                self.assertEqual(content, "{}")
                if provider == "openai":
                    request_url, request_payload, request_headers = request.call_args.args
                    self.assertEqual(request_url, "https://api.openai.com/v1/responses")
                    self.assertEqual(request_payload["model"], "gpt-4.1-mini")
                    self.assertEqual(request_payload["tools"], [{"type": "web_search"}])
                    self.assertEqual(
                        request_payload["text"]["format"]["type"],
                        "json_schema",
                    )
                    self.assertEqual(
                        request_headers,
                        {"Authorization": "Bearer test"},
                    )
                    self.assertEqual(sources[0]["url"], "https://data.gov.in/market-prices")
                if provider == "gemini":
                    self.assertEqual(
                        request.call_args.args[0],
                        "https://generativelanguage.googleapis.com/v1/interactions",
                    )
                    self.assertEqual(sources[0]["url"], "https://data.gov.in/market-prices")
                    self.assertEqual(
                        request.call_args.args[1]["tools"],
                        [{"type": "google_search"}],
                    )
                    self.assertEqual(
                        request.call_args.args[1]["response_format"]["mime_type"],
                        "application/json",
                    )
                    self.assertEqual(
                        request.call_args.args[2],
                        {"x-goog-api-key": "test", "Api-Revision": "2026-05-20"},
                    )

    def test_default_provider_is_search_grounded_openai(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(LLMAnalysisError, "Set OPENAI_API_KEY"):
                llm_analysis._generate_with_provider("prompt")

    def test_provider_http_errors_show_status_without_exposing_request_url(self):
        request_url = "https://generativelanguage.googleapis.com/v1beta?key=do-not-leak"
        response_body = json.dumps({
            "error": {
                "message": "The API key do-not-leak was denied",
                "status": "PERMISSION_DENIED",
            }
        }).encode()
        error = HTTPError(request_url, 403, "Forbidden", None, io.BytesIO(response_body))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "do-not-leak"}):
            with patch.object(llm_analysis, "urlopen", side_effect=error):
                with self.assertRaises(LLMAnalysisError) as raised:
                    llm_analysis._http_json(request_url, {}, {})

        self.assertIn("HTTP 403", str(raised.exception))
        self.assertIn("API key restrictions", str(raised.exception))
        self.assertNotIn("do-not-leak", str(raised.exception))
        self.assertIn("[redacted]", str(raised.exception))

    def test_provider_http_error_includes_provider_message(self):
        provider_message = "models/gemini-3.5-flash-lite is not available for interactions"
        error = HTTPError(
            "https://generativelanguage.googleapis.com/v1/interactions",
            404,
            "Not Found",
            None,
            io.BytesIO(json.dumps({"error": {"message": provider_message}}).encode()),
        )
        with patch.object(llm_analysis, "urlopen", side_effect=error):
            with self.assertRaisesRegex(LLMAnalysisError, provider_message):
                llm_analysis._http_json(error.url, {}, {})

    def test_gemini_without_grounding_sources_cannot_recommend(self):
        with self.assertRaisesRegex(LLMAnalysisError, "returned no web-search sources"):
            analyze_llm_purchase(
                self.payload,
                model_generator=lambda _prompt: (
                    "gemini",
                    "test-model",
                    json.dumps(model_response()),
                    [],
                ),
                weather_fetcher=lambda _origin: None,
                today=TODAY,
            )

    def test_openai_without_web_sources_cannot_recommend(self):
        with self.assertRaisesRegex(LLMAnalysisError, "OpenAI returned no web-search sources"):
            analyze_llm_purchase(
                self.payload,
                model_generator=lambda _prompt: (
                    "openai",
                    "test-model",
                    json.dumps(model_response()),
                    [],
                ),
                weather_fetcher=lambda _origin: None,
                today=TODAY,
            )

    def test_gemini_grounding_sources_are_in_the_report(self):
        sources = [{"title": "AGMARKNET", "url": "https://data.gov.in/market-prices"}]
        report = analyze_llm_purchase(
            self.payload,
            model_generator=lambda _prompt: (
                "gemini",
                "test-model",
                json.dumps(model_response()),
                sources,
            ),
            weather_fetcher=lambda _origin: None,
            today=TODAY,
        )
        self.assertEqual(report["data_status"], "search_grounded_llm_estimates")
        self.assertEqual(report["grounding_sources"], sources)

    def test_openai_web_search_sources_are_in_the_report(self):
        sources = [{"title": "AGMARKNET", "url": "https://data.gov.in/market-prices"}]
        report = analyze_llm_purchase(
            self.payload,
            model_generator=lambda _prompt: (
                "openai",
                "gpt-4.1-mini",
                json.dumps(model_response()),
                sources,
            ),
            weather_fetcher=lambda _origin: None,
            today=TODAY,
        )
        self.assertEqual(report["data_status"], "search_grounded_llm_estimates")
        self.assertEqual(report["grounding_sources"], sources)

    def test_auto_selects_one_hosted_provider_without_ambiguity(self):
        with patch.dict(os.environ, {
            "GRAINIQ_LLM_PROVIDER": "auto",
            "GEMINI_API_KEY": "test",
        }, clear=True):
            with patch.object(llm_analysis, "_http_json", return_value={
                "steps": [{
                    "type": "model_output",
                    "content": [{"type": "text", "text": "{}"}],
                }]
            }):
                provider, model, content, _sources = llm_analysis._generate_with_provider("prompt")
        self.assertEqual(provider, "gemini")
        self.assertEqual(model, "gemini-3.5-flash-lite")
        self.assertEqual(content, "{}")

        with patch.dict(os.environ, {
            "GRAINIQ_LLM_PROVIDER": "auto",
            "OPENAI_API_KEY": "test",
        }, clear=True):
            with patch.object(llm_analysis, "_http_json", return_value={
                "output": [{
                    "type": "message",
                    "content": [{
                        "type": "output_text",
                        "text": "{}",
                        "annotations": [{
                            "type": "url_citation",
                            "url": "https://example.com/source",
                        }],
                    }],
                }]
            }):
                provider, model, content, sources = llm_analysis._generate_with_provider("prompt")
        self.assertEqual(provider, "openai")
        self.assertEqual(model, "gpt-4.1-mini")
        self.assertEqual(content, "{}")
        self.assertEqual(sources[0]["url"], "https://example.com/source")

        with patch.dict(os.environ, {
            "GRAINIQ_LLM_PROVIDER": "auto",
            "GEMINI_API_KEY": "test",
            "OPENAI_API_KEY": "test",
        }, clear=True):
            with self.assertRaisesRegex(LLMAnalysisError, "Multiple hosted LLM keys"):
                llm_analysis._generate_with_provider("prompt")

    def test_parses_non_imd_weather_forecast(self):
        weather_payload = {
            "daily": {
                "time": ["2026-12-27"],
                "precipitation_sum": [2.5],
                "temperature_2m_min": [19],
                "temperature_2m_max": [30],
            }
        }
        response = io.BytesIO(json.dumps(weather_payload).encode())
        with patch.object(llm_analysis, "urlopen", return_value=nullcontext(response)) as open_url:
            weather = llm_analysis._fetch_weather("WARANGAL")

        self.assertEqual(weather["provider"], "Open-Meteo")
        self.assertFalse(weather["official_imd"])
        self.assertEqual(weather["forecast"][0]["precipitation_mm"], 2.5)
        self.assertIn("latitude=17.9689", open_url.call_args.args[0].full_url)


if __name__ == "__main__":
    unittest.main()
