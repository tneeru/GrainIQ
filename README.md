# GrainIQ

GrainIQ is a turmeric wholesale-deal prototype for the Guntur/Warangal-to-Kanpur corridor. Enter the supplier's **landed price in Kanpur**; the app returns an AI-generated BUY, NEGOTIATE, or NO_BUY recommendation.

## Important limits

- Historical source- and destination-market prices are **LLM estimates, not fetched or verified market records**. Models can invent values. The five-year comparisons are not evidence that those prices actually traded.
- Weather is fetched from the Open-Meteo forecast API and is clearly identified as **non-IMD**. Check the provider's current terms; commercial usage may require a separate license. It is short-range weather context, not a turmeric crop-yield or crop-suitability model. If weather is unavailable, the report marks it unknown and makes no weather-based adjustment.
- Recommendations and weather interpretation are unvalidated, very-low-confidence decision support. Verify current quotes and market prices with suppliers and official mandi sources; do not use the report as the sole basis for a purchase.
- Ollama is the default LLM provider and runs locally. If you choose a hosted provider, the deal details are sent to that provider. No API keys are stored in the repository.
- Generated model output is written to a temporary file for validation and removed when analysis finishes. It is not persisted by the app.

## Run locally

Requires Python 3.10 or newer. The app itself has no third-party Python dependencies.

Install [Ollama](https://ollama.com/), then download the default model:

```bash
ollama pull llama3.1:8b
```

Make sure Ollama is running at `http://127.0.0.1:11434`, then start GrainIQ:

```bash
python app.py
```

Open <http://127.0.0.1:8000>. The UI currently supports turmeric, Guntur or Warangal as the source, and Kanpur as the destination. The quote is treated as already landed in Kanpur; do not add freight again.

On Windows, `.\run-windows.ps1` starts the app after Python is installed. Start Ollama separately.

## LLM providers

Ollama is the no-cloud default. Set `GRAINIQ_LLM_PROVIDER` to `ollama`, `openai`, `anthropic`, or `gemini`. Hosted providers require their own API key in the environment:

```bash
GRAINIQ_LLM_PROVIDER=openai
OPENAI_API_KEY=...
```

Provider model names can be overridden with `GRAINIQ_OLLAMA_MODEL`, `GRAINIQ_OPENAI_MODEL`, `GRAINIQ_ANTHROPIC_MODEL`, or `GRAINIQ_GEMINI_MODEL`. Ollama's URL can be changed with `GRAINIQ_OLLAMA_URL`. Never commit API keys or paste them into source files.

The LLM is asked to estimate same-date source and destination prices for the previous five years, assess the supplied weather context, and return a recommendation. This is deliberately presented as an estimate: Ollama does not browse the web or retrieve official price records.

## API and tests

The UI calls `POST /api/v1/purchase-analyses/llm` with:

```json
{
  "commodity_id": "TURMERIC",
  "origin_market_id": "GUNTUR",
  "destination_market_id": "KANPUR",
  "quote_date": "2026-12-27",
  "quoted_price": 21000
}
```

`quoted_price` is INR per quintal, landed at Kanpur. The API validates the model's JSON structure, market/date bounds, price values, and recommendation label. It returns the provider/model, historical estimates, weather status, and prominent disclaimer.

Run tests with:

```bash
python -m unittest discover -s tests -v
```

The older `/api/v1/purchase-analyses/from-csv` endpoint remains available for manually uploaded market, weather, and trade exports. It is separate from the LLM-estimate workflow.
