$ErrorActionPreference = "Stop"

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3 is required. Install it from https://www.python.org/downloads/windows/ and enable 'Add Python to PATH'."
}

python --version
if ($LASTEXITCODE -ne 0) {
    throw "Could not start Python. Check that Python 3 is installed and available on PATH."
}

Write-Host "Starting GrainIQ with live-data-safe mode (no simulated recommendations)."
Write-Host "Open http://127.0.0.1:8000 in your browser. Press Ctrl+C to stop."
if (-not $env:GRAINIQ_LLM_PROVIDER) {
    $env:GRAINIQ_LLM_PROVIDER = "ollama"
}
python app.py
exit $LASTEXITCODE
