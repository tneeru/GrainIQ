# GrainIQ

GrainIQ is a turmeric wholesale-deal prototype for the Guntur/Warangal-to-Kanpur corridor. Enter the supplier's **landed price in Kanpur**; the app returns an AI-generated BUY, NEGOTIATE, or NO_BUY recommendation.

## Important limits

- Historical source- and destination-market prices are **LLM estimates, not verified market records**. Gemini uses Google Search grounding and the report shows returned source links; those links do not prove each estimate is accurate or provide a complete five-year mandi series. Ollama does not browse the web and is not used as a search provider.
- Weather is fetched from the Open-Meteo forecast API and is clearly identified as **non-IMD**. Check the provider's current terms; commercial usage may require a separate license. It is short-range weather context, not a turmeric crop-yield or crop-suitability model. If weather is unavailable, the report marks it unknown and makes no weather-based adjustment.
- Recommendations and weather interpretation are unvalidated, very-low-confidence decision support. Verify current quotes and market prices with suppliers and official mandi sources; do not use the report as the sole basis for a purchase.
- OpenAI is the default search-grounded provider and requires `OPENAI_API_KEY`. It uses the Responses API, built-in web search, and `gpt-4.1-mini` by default. Gemini is also supported through its Interactions API. Set `GRAINIQ_LLM_PROVIDER=ollama` for local, no-cloud inference (without web search); hosted providers receive deal details. Optional `auto` selection uses a single configured hosted key and refuses to choose if multiple keys are present. No API keys are stored in the repository.
- Generated model output is written to a temporary file for validation and removed when analysis finishes. It is not persisted by the app.

## Run locally

Requires Python 3.10 or newer. The app itself has no third-party Python dependencies.

For local Ollama inference, install [Ollama](https://ollama.com/) and download the model:

```bash
ollama pull llama3.1:8b
```

Make sure Ollama is running at `http://127.0.0.1:11434`, then start GrainIQ:

```bash
GRAINIQ_LLM_PROVIDER=ollama python app.py
```

For the hosted search-grounded default, configure an OpenAI API key before starting:

```bash
GRAINIQ_LLM_PROVIDER=openai OPENAI_API_KEY=your-key python app.py
```

Then open <http://127.0.0.1:8000>.

The UI currently supports turmeric, Guntur or Warangal as the source, and Kanpur as the destination. The quote is treated as already landed in Kanpur; do not add freight again.

On Windows, `.\run-windows.ps1` starts the app after Python is installed. Start Ollama separately.

### Run app and Ollama in Docker

With Docker installed and running:

```bash
docker compose up --build -d
docker compose exec ollama ollama pull llama3.1:8b
```

Then open <http://127.0.0.1:8000>. The app and Ollama share a private Docker network; the model is stored in a persistent Docker volume.

## LLM providers

Set `GRAINIQ_LLM_PROVIDER` to `auto`, `ollama`, `openai`, `anthropic`, or `gemini`. Hosted providers require their own API key in the environment:

```bash
GRAINIQ_LLM_PROVIDER=openai
OPENAI_API_KEY=...
```

Provider model names can be overridden with `GRAINIQ_OLLAMA_MODEL`, `GRAINIQ_OPENAI_MODEL`, `GRAINIQ_ANTHROPIC_MODEL`, or `GRAINIQ_GEMINI_MODEL`. Ollama's URL can be changed with `GRAINIQ_OLLAMA_URL`; hosted provider endpoints can be changed with `GRAINIQ_OPENAI_URL`, `GRAINIQ_ANTHROPIC_URL`, or `GRAINIQ_GEMINI_URL`. Never commit API keys or paste them into source files.

The LLM is asked to estimate same-date source and destination prices for the previous five years, assess the supplied weather context, and return a recommendation. OpenAI and Gemini use their built-in web search and return source links; if either returns no search sources, the app refuses to produce a recommendation. Search may still fail to find exact dated prices, and the estimates are not official price records.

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

## Invite-only hosted beta

`render.yaml` and `Dockerfile` provide a Render Blueprint deployment. The blueprint configures OpenAI as the hosted LLM provider and prompts for `OPENAI_API_KEY` and `GRAINIQ_ACCESS_TOKEN`; enter both as provider-managed secrets, not in GitHub files. Generate a high-entropy invite code with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Share that code only with invited users. The analysis API requires it as a bearer token; the browser prompts for it and keeps it in memory only. The `/healthz` endpoint is available to the hosting provider. Render's free tier may sleep when idle; production uptime or higher model usage may require paid hosting/provider plans. Deployment still requires your Render account and your own LLM API key.
