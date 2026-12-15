param(
    [string]$Model = "gemma4:12b",
    [int]$Limit = 5,
    [ValidateRange(1, 3600)]
    [int]$ProgressInterval = 10,
    [ValidateRange(0, 131072)]
    [int]$NumPredict = 0,
    [switch]$NoThinking,
    [switch]$ApproximateEvidence,
    [switch]$Force,
    [switch]$HumanCalibration,
    [switch]$StrictRubric
)

$ErrorActionPreference = "Stop"
$python = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Virtual environment missing. Run .\setup_windows.ps1 first."
}

$env:OLLAMA_MODEL = $Model
$arguments = @("-u", "src\score_specs.py", "--limit", $Limit, "--progress-interval", $ProgressInterval)
if ($Force) { $arguments += "--force" }
if ($NumPredict -gt 0) { $arguments += @("--num-predict", $NumPredict) }
if ($NoThinking) { $arguments += "--no-thinking" }
if ($ApproximateEvidence) { $arguments += @("--evidence-mode", "approximate") }
if ($HumanCalibration) { $arguments += "--human-calibration" }
if ($StrictRubric) { $arguments += "--strict-rubric" }
$modeParts = @()
if ($NoThinking) { $modeParts += "no_thinking" }
if ($ApproximateEvidence) { $modeParts += "approximate" }
if ($HumanCalibration) { $modeParts += "human_calibrated" }
if ($StrictRubric) { $modeParts += "strict_rubric" }
$outputDirectory = "outputs"
if ($modeParts.Count -gt 0) { $outputDirectory = Join-Path "outputs" ($modeParts -join "_") }

Write-Host "Scoring $Limit specifications with $Model. Successful results are cached incrementally."
& $python $arguments
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $python "src\analyze.py" "--output-dir" $outputDirectory
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "Done. See $outputDirectory\spec_scores.csv and $outputDirectory\graphs\."

