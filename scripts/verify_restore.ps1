<#
.SYNOPSIS
    Verify a backup by restoring it into a separate *_test database (python -m src.database.verify_restore).

.DESCRIPTION
    Phase 11 (G12). Runs from the project's .venv; all arguments are passed through.
    The restore target must end with _test and must not be DB_NAME or TEST_DB_NAME
    (default sales_warehouse_restore_test). It must not exist yet: an existing database is
    never overwritten, and pg_restore is never run with --clean or --create. The checksum is
    verified first; then the schema, a read-only reconciliation and the KPI scorecard are
    checked and compared with the evidence recorded at backup time.
    The restored database is left in place; dropping it is a separate, explicit command
    that repeats the name guard and needs --confirm with the same name.
    Exits with the exact exit code of the Python command (0 = verified; see docs/operations.md).

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_restore.ps1 verify --backup backups\sales_warehouse_20270101_020000.dump

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_restore.ps1 drop --target sales_warehouse_restore_test --confirm sales_warehouse_restore_test
#>

$ErrorActionPreference = 'Stop'

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$Activate = Join-Path $ProjectRoot '.venv\Scripts\Activate.ps1'
$RestoreArgs = @($args)

Set-Location -LiteralPath $ProjectRoot
if (-not (Test-Path -LiteralPath $Python)) {
    Write-Error "Python virtual environment not found at $Python. Create it first (docs/environment_setup.md)." -ErrorAction Continue
    exit 7
}
if (Test-Path -LiteralPath $Activate) { . $Activate }
Set-StrictMode -Version 3.0  # after activation: Activate.ps1 is not written for strict mode

& $Python -m src.database.verify_restore @RestoreArgs
$code = $LASTEXITCODE
if ($null -eq $code) { $code = 7 }
exit $code
