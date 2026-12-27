# Learning PostgreSQL server for stage 0 (no Docker, no admin rights, no Windows service).
#
#   powershell -ExecutionPolicy Bypass -File scripts\pg.ps1 start
#   powershell -ExecutionPolicy Bypass -File scripts\pg.ps1 stop
#   powershell -ExecutionPolicy Bypass -File scripts\pg.ps1 reset     (deletes ONLY <Root>\pg)
#   powershell -ExecutionPolicy Bypass -File scripts\pg.ps1 status
#
# Defaults: 127.0.0.1:5540, data in <main repo>\.local\pg, connection info in <main repo>\.local\pg.json
# (host, port, admin, reader, writer; each account has user and password). The file is written LAST,
# after the server answers. Passwords are never printed.
# For checking the script itself use another folder and port:  -Root C:\temp\x -Port 5541
# The server on port 5432 belongs to the owner and is never touched.
#
# Source is ASCII only on purpose: Windows PowerShell 5.1 reads BOM-less files as ANSI.

param(
    [Parameter(Position = 0, Mandatory = $true)]
    [ValidateSet('start', 'stop', 'reset', 'status')]
    [string]$Command,
    [int]$Port = 5540,
    [string]$Root = ''
)

$ErrorActionPreference = 'Stop'
$PgBin = 'C:\Program Files\PostgreSQL\16\bin'
$Marker = '.analyst-learning-server'

if ($Port -eq 5432) { throw 'Port 5432 is the owner server. Refusing.' }

function Get-MainLocal {
    $dir = Split-Path -Parent $PSCommandPath
    $common = (& git -C $dir rev-parse --path-format=absolute --git-common-dir) | Select-Object -First 1
    if (-not $common) { throw 'Cannot find the main repository (git rev-parse --git-common-dir failed).' }
    $main = Split-Path -Parent ([string]$common).Replace('/', '\')
    return (Join-Path $main '.local')
}

if (-not $Root) { $Root = Get-MainLocal }
$Root = [IO.Path]::GetFullPath($Root)
$DataDir = Join-Path $Root 'pg'
$LogFile = Join-Path $Root 'pg.log'
$InfoFile = Join-Path $Root 'pg.json'
$PendingFile = Join-Path $Root 'pg.pending.json'

function New-Secret {
    $bytes = New-Object 'byte[]' 24
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $rng.Dispose()
    $alphabet = 'abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    $sb = New-Object Text.StringBuilder
    foreach ($b in $bytes) { [void]$sb.Append($alphabet[$b % $alphabet.Length]) }
    return $sb.ToString()
}

function Write-Utf8 {
    param([string]$Path, [string]$Text)
    [IO.File]::WriteAllText($Path, $Text, (New-Object Text.UTF8Encoding($false)))
}

function Invoke-Pg {
    # Runs a PostgreSQL tool, returns exit code; output goes to files under $Root.
    param([string]$Exe, [string[]]$Arguments, [string]$Tag, [switch]$Quiet)
    $out = Join-Path $Root "tool-$Tag.out"
    $err = Join-Path $Root "tool-$Tag.err"
    $quoted = ($Arguments | ForEach-Object { if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }) -join ' '
    # No -Wait: it would also wait for the postmaster that pg_ctl leaves running.
    $p = Start-Process -FilePath (Join-Path $PgBin $Exe) -ArgumentList $quoted -PassThru `
        -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $p.Handle
    $p.WaitForExit()
    $code = $p.ExitCode
    if ($code -ne 0 -and -not $Quiet) {
        $msg = (Get-Content -Raw -ErrorAction SilentlyContinue $err)
        Write-Host ("{0} failed (exit {1}): {2}" -f $Exe, $code, $msg)
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $out, $err
    return $code
}

function Test-Running {
    if (-not (Test-Path (Join-Path $DataDir 'postmaster.pid'))) { return $false }
    $code = Invoke-Pg 'pg_ctl.exe' @('status', '-D', $DataDir) 'status' -Quiet
    return ($code -eq 0)
}

function Invoke-Psql {
    param([string]$User, [string]$Password, [string]$Sql, [string]$Database = 'postgres')
    $env:PGPASSWORD = $Password
    try {
        $tmp = Join-Path $Root 'tool-sql.sql'
        Write-Utf8 $tmp $Sql
        $code = Invoke-Pg 'psql.exe' @('-h', '127.0.0.1', '-p', "$Port", '-U', $User, '-d', $Database,
            '-v', 'ON_ERROR_STOP=1', '-q', '-f', $tmp) 'psql'
        Remove-Item -Force -ErrorAction SilentlyContinue $tmp
        return $code
    }
    finally { Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue }
}

function Wait-Ready {
    for ($i = 0; $i -lt 60; $i++) {
        $code = Invoke-Pg 'pg_isready.exe' @('-h', '127.0.0.1', '-p', "$Port") 'ready' -Quiet
        if ($code -eq 0) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Initialize-Server {
    New-Item -ItemType Directory -Force -Path $Root | Out-Null
    $secrets = [ordered]@{
        host   = '127.0.0.1'
        port   = $Port
        admin  = [ordered]@{ user = 'admin'; password = (New-Secret) }
        reader = [ordered]@{ user = 'reader'; password = (New-Secret) }
        writer = [ordered]@{ user = 'writer'; password = (New-Secret) }
    }
    # Kept until the very end so an interrupted first start can be resumed.
    Write-Utf8 $PendingFile ($secrets | ConvertTo-Json -Depth 4)

    $pwfile = Join-Path $Root 'pg.pwfile'
    Write-Utf8 $pwfile $secrets.admin.password
    try {
        $code = Invoke-Pg 'initdb.exe' @('-D', $DataDir, '-U', 'admin', '--pwfile', $pwfile,
            '--auth-local=scram-sha-256', '--auth-host=scram-sha-256', '--encoding=UTF8',
            '--locale=C', '--locale-provider=icu', '--icu-locale=ru-RU') 'initdb'
        if ($code -ne 0) { throw 'initdb failed' }
    }
    finally { Remove-Item -Force -ErrorAction SilentlyContinue $pwfile }

    Write-Utf8 (Join-Path $DataDir $Marker) 'created by scripts/pg.ps1; reset may delete this folder'

    # Only TCP on loopback, only scram-sha-256.
    Write-Utf8 (Join-Path $DataDir 'pg_hba.conf') "host all all 127.0.0.1/32 scram-sha-256`n"
    $conf = @"

# --- analyst-desktop learning server ---
listen_addresses = '127.0.0.1'
port = $Port
password_encryption = scram-sha-256
max_connections = 100
# learning data only: speed over durability
fsync = off
synchronous_commit = off
full_page_writes = off
timezone = 'UTC'
log_timezone = 'UTC'
"@
    Add-Content -Path (Join-Path $DataDir 'postgresql.conf') -Value $conf -Encoding Ascii
    return $secrets
}

function Start-Server {
    $env:PGCLIENTENCODING = 'UTF8'
    $secrets = $null
    $fresh = $false
    if (-not (Test-Path (Join-Path $DataDir 'PG_VERSION'))) {
        if (Test-Path $InfoFile) { Remove-Item -Force $InfoFile }
        if (Test-Path $DataDir) { throw "$DataDir exists but is not a PostgreSQL data directory. Run reset first." }
        $secrets = Initialize-Server
        $fresh = $true
    }
    elseif (-not (Test-Path $InfoFile)) {
        if (-not (Test-Path $PendingFile)) { throw 'Data exists but passwords are lost. Run reset, then start.' }
        $secrets = Get-Content -Raw $PendingFile | ConvertFrom-Json
        $fresh = $true   # roles may not exist yet; creation below is idempotent
    }

    if (-not (Test-Running)) {
        # The server must not inherit our handles (otherwise whoever waits for our output waits forever),
        # so it is started through WMI: the process is created by the WMI service, not by us.
        $cmd = '"{0}" start -D "{1}" -l "{2}" -t 60' -f (Join-Path $PgBin 'pg_ctl.exe'), $DataDir, $LogFile
        $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd }
        if ($r.ReturnValue -ne 0) { throw "Cannot launch pg_ctl (WMI code $($r.ReturnValue))." }
    }
    if (-not (Wait-Ready)) { throw 'Server did not become ready within 30 s.' }

    if ($fresh) {
        $r = $secrets.reader.password
        $w = $secrets.writer.password
        $sql = @"
DO `$`$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'reader') THEN CREATE ROLE reader LOGIN; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'writer') THEN CREATE ROLE writer LOGIN; END IF;
END
`$`$;
ALTER ROLE reader PASSWORD '$r' NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE writer PASSWORD '$w' NOSUPERUSER CREATEDB NOCREATEROLE;
GRANT pg_read_all_data TO reader;
GRANT pg_read_all_data, pg_write_all_data TO writer;
ALTER ROLE reader SET default_transaction_read_only = on;
"@
        $code = Invoke-Psql 'admin' $secrets.admin.password $sql
        if ($code -ne 0) { throw 'Creating accounts failed.' }
        # Written last: the file means "server answers and accounts exist".
        $final = [ordered]@{
            host   = '127.0.0.1'
            port   = $Port
            admin  = [ordered]@{ user = $secrets.admin.user; password = $secrets.admin.password }
            reader = [ordered]@{ user = 'reader'; password = $r }
            writer = [ordered]@{ user = 'writer'; password = $w }
        }
        Write-Utf8 $InfoFile ($final | ConvertTo-Json -Depth 4)
        Remove-Item -Force -ErrorAction SilentlyContinue $PendingFile
        Write-Host "Server created and started on 127.0.0.1:$Port. Connection info: $InfoFile"
    }
    else {
        Write-Host "Server is running on 127.0.0.1:$Port."
    }
}

function Stop-Server {
    if (-not (Test-Path (Join-Path $DataDir 'PG_VERSION'))) { Write-Host 'No data directory; nothing to stop.'; return }
    if (-not (Test-Running)) { Write-Host 'Server is not running.'; return }
    $code = Invoke-Pg 'pg_ctl.exe' @('stop', '-D', $DataDir, '-m', 'fast', '-w', '-t', '60') 'stop'
    if ($code -ne 0) { throw 'pg_ctl stop failed.' }
    Write-Host 'Server stopped.'
}

function Reset-Server {
    $full = [IO.Path]::GetFullPath($DataDir)
    if ((Split-Path -Leaf $full) -ne 'pg' -or ([IO.Path]::GetFullPath((Split-Path -Parent $full)) -ne $Root)) {
        throw "Refusing to delete $full"
    }
    if (-not (Test-Path $full)) { Write-Host 'Nothing to delete.' }
    else {
        if (-not (Test-Path (Join-Path $full $Marker))) {
            throw "Refusing to delete $full : marker file $Marker is missing (not created by this script)."
        }
        Stop-Server
        Remove-Item -Recurse -Force $full
        Write-Host "Deleted $full"
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $InfoFile, $PendingFile, $LogFile
}

switch ($Command) {
    'start'  { Start-Server }
    'stop'   { Stop-Server }
    'reset'  { Reset-Server }
    'status' {
        if (Test-Running) { Write-Host "running on 127.0.0.1:$Port" } else { Write-Host 'not running' }
    }
}
