$ErrorActionPreference = "Stop"

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python was not found. Install Python 3.11+ and enable 'Add python.exe to PATH'."
}
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    throw "Ollama was not found. Install Ollama for Windows, reopen PowerShell, and retry."
}

python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt

Write-Host "Environment ready. Next: ollama pull gemma4:12b"
Write-Host "Then run: .\run_pilot.ps1 -Model 'gemma4:12b' -Limit 5"

