<#
.SYNOPSIS
    Run the complete pipeline (python -m src.pipeline.run_pipeline) from the project's .venv.

.DESCRIPTION
    Phase 11 (G2). Intended for Windows Task Scheduler and for manual runs.
    - Works from any current directory: it changes to the project root first.
    - Activates .venv and runs the pipeline with every argument passed through unchanged.
    - Exits with the pipeline's exact exit code (0 = success, including "no new data";
      see docs/operations.md, "Exit codes"). Errors are never swallowed.
    - Appends one start line and one end line (time, arguments, exit code) to
      logs\run_pipeline_ps.log. Credentials are never written: the .env file is read only by
      Python, and only the arguments of this script are logged.
    The pipeline's own detailed log is logs\pipeline.log; one JSON line per run goes to
    logs\pipeline_runs.jsonl.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_pipeline.ps1 --dry-run

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_pipeline.ps1 --expect-baseline --report kpi/01_kpi_scorecard
#>

$ErrorActionPreference = 'Stop'

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $ProjectRoot 'logs'
$WrapperLog = Join-Path $LogDir 'run_pipeline_ps.log'
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$Activate = Join-Path $ProjectRoot '.venv\Scripts\Activate.ps1'
$PipelineArgs = @($args)

function Write-WrapperLog([string] $Message) {
    if (-not (Test-Path -LiteralPath $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }
    $line = '{0} | run_pipeline.ps1 | {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -LiteralPath $WrapperLog -Value $line -Encoding UTF8
}

Set-Location -LiteralPath $ProjectRoot

if (-not (Test-Path -LiteralPath $Python)) {
    Write-WrapperLog "FAILED before start: $Python not found (create .venv; see docs/environment_setup.md)"
    Write-Error "Python virtual environment not found at $Python. Create it first (docs/environment_setup.md)." -ErrorAction Continue
    exit 10
}
if (Test-Path -LiteralPath $Activate) { . $Activate }
Set-StrictMode -Version 3.0  # after activation: Activate.ps1 is not written for strict mode

Write-WrapperLog ("start: python -m src.pipeline.run_pipeline {0}" -f ($PipelineArgs -join ' '))
& $Python -m src.pipeline.run_pipeline @PipelineArgs
$code = $LASTEXITCODE
if ($null -eq $code) { $code = 10 }
Write-WrapperLog ("end: exit code {0}" -f $code)
exit $code
