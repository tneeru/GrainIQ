# GrainIQ

An early buyer-facing prototype for turmeric sourcing intelligence. By default it abstains from BUY / WAIT recommendations until verified source data is connected.

## Run locally

Requires Python 3.10 or newer; there are no third-party dependencies.

### Windows PowerShell

From the GrainIQ project folder:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\run-windows.ps1
```

Or start it directly:

```powershell
python app.py
```

Open <http://127.0.0.1:8000>. The process runs on your own PC, so it uses your PC's network access. The current build still does **not** fetch source data; it displays `INSUFFICIENT_EVIDENCE` until official data adapters are implemented and configured.

### macOS / Linux

```bash
python app.py
```

Open <http://127.0.0.1:8000>.

Run the focused test suite:

```bash
python -m unittest discover -s tests -v
```

## Data status and source roles

- **AGMARKNET / data.gov.in** is the required primary source for mandi prices and arrivals. Five years of grade- and unit-matched records are needed for the pilot.
- **India Meteorological Department (IMD)** is the required official weather source for origin-region observations and forecasts, aligned to the crop calendar.
- **Spices Board of India** (<https://www.indianspices.com/box2info.html>) is an official source for spice-sector information and export context. **Ministry of Commerce TradeStat** is a candidate for dated trade/export demand proxies. Neither directly measures current local consumption.
- The **Department of Consumer Affairs daily-price page** supplied by the user is a supplementary retail benchmark for commodities it covers, not mandi prices or arrivals.
- **MCX** is a regulated exchange, not a government dataset. Use only as an optional price-discovery signal when an active, relevant contract and permitted market-data access are confirmed.
- **NCDEX Live Spot** (<https://www.ncdex.com/markets/livespot>) may provide a secondary spot-price signal if turmeric is covered and the market, grade, timestamp, and usage rights are verified. It is not a government source or a substitute for a five-year mandi series.
- **IndiaMART** listings are supplier asking-price leads, not verified transactions. Confirm grade, lot size, stock, location, quote validity, and the seller directly.
- **Amazon / Flipkart** offers are packaged retail observations. Brand, packaging, promotion, delivery, and retail margin make them non-comparable to bulk mandi prices without a carefully matched product basis.
- **Google Search / Trends** can help discover sources or relative search interest, but search snippets are not a five-year price history and Trends is not a price or sales-volume series.
- **CommodityOnline** is a private aggregator and is not treated as primary evidence.

No live provider is currently connected. The official hosts could not be resolved from this workspace, so endpoint access, API terms, data coverage, and schemas still need verification. The app returns `INSUFFICIENT_EVIDENCE` rather than inventing a recommendation.

## Assess a seller's source-market quote

The primary question GrainIQ answers is: **is the seller's quote reasonable for this variety at the source today, or does the evidence favor negotiating or waiting?** Enter the seller's quote date and price per quintal, choose the source mandi, and upload three exports:

1. **AGMARKNET / data.gov.in mandi history** for the selected source market only, turmeric, the exact seller variety/grade, modal price, arrivals, and INR per quintal. GrainIQ requires at least 4 years 9 months of history, 60+ matched prices, and a latest observation within 14 days.
2. **Current IMD forecast** for the source region, issued within 3 days and valid within the next 10 days. Include rainfall/temperature and official warning text.
3. **Official trade/export history** with the latest turmeric observation and the same period one year earlier, in the same unit, to avoid treating seasonal month-to-month changes as demand direction.

The app compares the seller's quote with the recent source-market median and range, shows where it sits in the five-year price distribution, and plots the five-year weekly-median price history with the offer as a reference line. A simple capped trend baseline projects the selected 7-, 15-, or 30-day direction. Arrivals, weather warnings, and recent exports are shown as separate supply/risk context; they are not converted into unsupported crop-yield forecasts.

The decision is **BUY**, **WAIT**, or **NEGOTIATE**, with the evidence behind it. Transparent heuristic triggers include a quote more than 3% above the current mandi median (negotiate), a falling trend or arrivals up at least 20% with an offer not at least 3% below the benchmark (wait), a listed IMD warning (pause and review), or a rising trend with a quote within 2% of the benchmark (buy now). A quote at least 1% below the matched median is also considered favorable when no higher-priority risk applies. These thresholds are adjustable only after buyer review and backtesting; they are not validated market rules.

**Confidence is deliberately capped at LOW**: user-uploaded files are not authenticated automatically, the trend model is not backtested, national exports are only a broad demand proxy, and weather is not modeled for crop-specific yield impact. A historical percentile is descriptive, not a probability. GrainIQ does not average unlike retail, supplier-asking, exchange, and mandi prices, and it does not claim a guaranteed purchase outcome.

Download the CSV header templates in the app. Dates accept `YYYY-MM-DD` and `DD/MM/YYYY`; each upload is limited to 5 MB. Optional source URLs are retained only when they use an allowed official HTTPS domain; this is a user-supplied reference, not proof the CSV came from that page. Raw CSVs are staged in a temporary directory and deleted after the report is generated. Only derived metrics, weekly median history, hashes, row counts, and safe source links are returned to the browser; the server does not persist the uploads or report. The buyer must download/export source data; automatic provider collection is not connected yet.

## How to combine price signals

Do not average raw marketplace, retail, exchange, and mandi prices together. Keep separate time series by source and price basis, then normalize each observation to a known commodity variety/grade, quality, location, date, currency, and INR per quintal. Record whether the value is an asking price, modal mandi observation, completed transaction, or futures settlement; include lot size, taxes, freight, packaging, and quote validity where applicable.

Use AGMARKNET/mandi data for the five-year wholesale baseline. Treat IndiaMART quotes as verified only after direct supplier confirmation. Keep Amazon/Flipkart as retail-premium context for truly comparable turmeric products. Compare the channels through explicit spreads (for example, retail-to-wholesale), not one blended average. Google-derived results can discover reports; they cannot backfill missing historical prices. Start archiving permitted marketplace observations now and report their actual coverage length rather than implying five years of history.

Use robust summaries only within a comparable source/grade/location/time bucket, show source coverage and dispersion, and reduce confidence or abstain when quotes are sparse, stale, or mismatched. Demand should use dated arrivals, trade/export records, and verified transaction or sales data where available; search interest and listing counts are weak proxies, not measured demand.

To view the old simulated UI explicitly, run:

```bash
GRAINIQ_DEMO_MODE=1 python app.py
```

In Windows PowerShell:

```powershell
$env:GRAINIQ_DEMO_MODE = "1"
python app.py
```

The optional dashboard demo is simulated and must not be used for procurement. Before using quote decisions in real purchasing, verify the source files and grade/unit mappings, establish licensed automated feeds where possible, calibrate thresholds with buyers, and backtest against simple seasonal and persistence baselines.
