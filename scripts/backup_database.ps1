<#
.SYNOPSIS
    Create a validated, checksummed backup of the warehouse database (python -m src.database.backup).

.DESCRIPTION
    Phase 11 (G12). Runs from the project's .venv; all arguments are passed through.
    By default pg_dump runs inside the Docker container sales-warehouse-db (PostgreSQL 17
    client tools of the server image; nothing to install on Windows). The backup goes to
    backups\<db>_YYYYMMDD_HHMMSS.dump with a .sha256 checksum and a .json evidence file,
    is validated with pg_restore --list, and only then are valid backups beyond the newest
    7 deleted. A failed or interrupted backup never deletes or replaces an existing one.
    The password reaches pg_dump only through the PGPASSWORD environment variable.
    Exits with the exact exit code of the Python command (0 = backup OK; see docs/operations.md).
    backups\ is excluded from Git (.gitignore): backups are never committed.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\backup_database.ps1

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\backup_database.ps1 --keep 7 --container sales-warehouse-db
#>

$ErrorActionPreference = 'Stop'

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$Activate = Join-Path $ProjectRoot '.venv\Scripts\Activate.ps1'
$BackupArgs = @($args)

Set-Location -LiteralPath $ProjectRoot
if (-not (Test-Path -LiteralPath $Python)) {
    Write-Error "Python virtual environment not found at $Python. Create it first (docs/environment_setup.md)." -ErrorAction Continue
    exit 4
}
if (Test-Path -LiteralPath $Activate) { . $Activate }
Set-StrictMode -Version 3.0  # after activation: Activate.ps1 is not written for strict mode

& $Python -m src.database.backup @BackupArgs
$code = $LASTEXITCODE
if ($null -eq $code) { $code = 4 }
exit $code
