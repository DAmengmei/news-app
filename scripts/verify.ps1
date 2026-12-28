[CmdletBinding()]
param(
    [ValidateSet('smoke', 'backend', 'frontend', 'e2e', 'all')]
    [string]$Suite = 'all'
)

# Unified verification entry point for Windows PowerShell 5.1+.
# Every suite really runs and any failure exits non-zero.

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $repoRoot
$script:composeBaseFiles = @('-f', 'docker-compose.yml', '-f', 'docker-compose.dev.yml')
$script:defaultE2EAdminEmail = 'e2e.admin@example.test'
# Synthetic password for the isolated E2E stack only; never a real credential.
$script:defaultE2EAdminPassword = 'Meridian-Setup-Only-2026!xQ'

function Write-Step {
    param([string]$Message)
    Write-Host ''
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function New-ComposeArgs {
    param([string]$Project)
    return @('compose', '-p', $Project) + $script:composeBaseFiles
}

function Invoke-Docker {
    param(
        [Parameter(Mandatory = $true)][string]$Title,
        [Parameter(Mandatory = $true)][string[]]$DockerArgs
    )
    Write-Step $Title
    $ErrorActionPreference = 'Continue'
    & docker @DockerArgs
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        $safeArgs = @($DockerArgs | ForEach-Object {
            [regex]::Replace([string]$_, '(?i)(JW_BOOTSTRAP_ADMIN_PASSWORD=)[^\s]+', '$1***')
        })
        throw "docker command failed (exit $code): docker $($safeArgs -join ' ')"
    }
}

function Invoke-DockerOutput {
    param([Parameter(Mandatory = $true)][string[]]$DockerArgs)
    $ErrorActionPreference = 'Continue'
    $lines = & docker @DockerArgs 2>&1
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        throw "docker command failed (exit $code): docker $($DockerArgs -join ' ')"
    }
    $text = (($lines | ForEach-Object { $_.ToString() }) -join "`n").Trim()
    return $text
}

function Stop-ComposeQuietly {
    param([string[]]$DockerArgs)
    $ErrorActionPreference = 'Continue'
    & docker @DockerArgs *> $null
}

function Get-DotEnvValue {
    param(
        [Parameter(Mandatory = $true)][string]$Key,
        [string]$DefaultValue = ''
    )
    $envFile = Join-Path $repoRoot '.env'
    if (Test-Path -LiteralPath $envFile) {
        $pattern = "^\s*" + [regex]::Escape($Key) + "\s*=\s*(.*?)\s*$"
        foreach ($line in Get-Content -LiteralPath $envFile -Encoding UTF8) {
            if ($line -match $pattern) {
                $value = $Matches[1].Trim().Trim('"').Trim("'")
                return $value
            }
        }
    }
    return $DefaultValue
}

function Get-HttpStatus {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [int]$TimeoutSec = 5
    )
    $ErrorActionPreference = 'Continue'
    $result = & curl.exe -k -sS --max-time $TimeoutSec -o NUL -w "%{http_code}" $Url 2>$null
    if ($LASTEXITCODE -ne 0) {
        return '000'
    }
    return (($result | Out-String).Trim())
}

function Get-HttpBody {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [int]$TimeoutSec = 5
    )
    $ErrorActionPreference = 'Continue'
    $result = & curl.exe -k -sS --max-time $TimeoutSec $Url 2>$null
    if ($LASTEXITCODE -ne 0) {
        return ''
    }
    return (($result | Out-String).Trim())
}

function Wait-HttpStatus {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$Expected,
        [int]$TimeoutSec = 60,
        [string]$Label = ''
    )
    if (-not $Label) { $Label = $Url }
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $last = '<none>'
    while ((Get-Date) -lt $deadline) {
        $last = Get-HttpStatus -Url $Url
        if ($last -eq $Expected) {
            Write-Host "  OK: $Label -> HTTP $last"
            return
        }
        Start-Sleep -Milliseconds 500
    }
    throw "Timed out waiting for $Label to return HTTP $Expected (last: $last)"
}

function Wait-DockerHealth {
    param(
        [Parameter(Mandatory = $true)][string]$ContainerId,
        [int]$TimeoutSec = 30
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $health = '<none>'
    while ((Get-Date) -lt $deadline) {
        $health = Invoke-DockerOutput -DockerArgs @('inspect', '--format', '{{.State.Health.Status}}', $ContainerId)
        if ($health -eq 'healthy') {
            return
        }
        Start-Sleep -Milliseconds 500
    }
    throw "Container $ContainerId did not become healthy (last: $health)"
}

function Assert-Environment {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw 'docker CLI not found on PATH.'
    }
    $envFile = Join-Path $repoRoot '.env'
    if (-not (Test-Path -LiteralPath $envFile)) {
        throw '.env not found. Copy .env.example to .env before running verification (see README).'
    }
    $ErrorActionPreference = 'Continue'
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        throw 'Docker daemon is not reachable. Start Docker Desktop and retry.'
    }
}

function Invoke-Smoke {
    $compose = New-ComposeArgs -Project 'today-meridian-dev'
    Invoke-Docker -Title 'Validate Compose configuration' -DockerArgs ($compose + @('config', '--quiet'))
    Invoke-Docker -Title 'Build images' -DockerArgs ($compose + @('build'))
    Invoke-Docker -Title 'Start PostgreSQL and wait until healthy' -DockerArgs ($compose + @('up', '-d', '--wait', 'postgres'))
    Invoke-Docker -Title 'Run database migrations' -DockerArgs ($compose + @('run', '--rm', '--no-deps', 'api', 'alembic', 'upgrade', 'head'))
    Invoke-Docker -Title 'Start API, Worker and gateway' -DockerArgs ($compose + @('up', '-d', '--wait'))
    Invoke-Docker -Title 'Show service status' -DockerArgs ($compose + @('ps'))

    $httpsPort = $env:DEV_HTTPS_PORT
    if (-not $httpsPort) {
        $httpsPort = Get-DotEnvValue -Key 'DEV_HTTPS_PORT' -DefaultValue '8443'
    }
    if (-not $httpsPort) { $httpsPort = '8443' }
    $baseUrl = "https://localhost:$httpsPort"

    Wait-HttpStatus -Url "$baseUrl/api/v1/health/live" -Expected '200' -TimeoutSec 60 -Label 'API liveness via Caddy'
    Wait-HttpStatus -Url "$baseUrl/api/v1/health/ready" -Expected '200' -TimeoutSec 60 -Label 'API readiness via Caddy'
    $readyBody = (Get-HttpBody -Url "$baseUrl/api/v1/health/ready") | ConvertFrom-Json
    if (-not $readyBody.ok -or $readyBody.data.status -ne 'ready') {
        throw 'Readiness payload is not ready.'
    }
    Write-Host "  Readiness payload: status=$($readyBody.data.status), database=$($readyBody.data.database)"

    $modeProbe = @(
        'import os'
        'from app.config import get_settings'
        's = get_settings()'
        "print(s.source_mode, s.llm_mode, s.mail_mode, s.push_mode, 'envfile=' + str(os.path.exists('/app/.env')))"
    ) -join "`n"
    $probe = Invoke-DockerOutput -DockerArgs ($compose + @('exec', '-T', 'api', 'python', '-c', $modeProbe))
    Write-Host "  Runtime probe: $probe"
    if ($probe -ne 'fixture stub capture stub envfile=False') {
        throw "Development stack must use offline modes and contain no baked .env (got: $probe)"
    }

    Invoke-Docker -Title 'Stop PostgreSQL to verify degraded readiness' -DockerArgs ($compose + @('stop', 'postgres'))
    Wait-HttpStatus -Url "$baseUrl/api/v1/health/live" -Expected '200' -TimeoutSec 20 -Label 'API liveness while PostgreSQL is stopped'
    Wait-HttpStatus -Url "$baseUrl/api/v1/health/ready" -Expected '503' -TimeoutSec 20 -Label 'API readiness while PostgreSQL is stopped'
    $downBody = (Get-HttpBody -Url "$baseUrl/api/v1/health/ready") | ConvertFrom-Json
    if ($downBody.ok -ne $false -or $downBody.error.code -ne 'NOT_READY') {
        throw 'Readiness outage payload is not the expected NOT_READY error envelope.'
    }
    Write-Host '  Readiness during outage: HTTP 503 NOT_READY'
    Invoke-Docker -Title 'Restart PostgreSQL' -DockerArgs ($compose + @('up', '-d', '--wait', 'postgres'))
    Wait-HttpStatus -Url "$baseUrl/api/v1/health/ready" -Expected '200' -TimeoutSec 60 -Label 'API readiness after PostgreSQL restart'

    $workerId = Invoke-DockerOutput -DockerArgs ($compose + @('ps', '-q', 'worker'))
    if (-not $workerId) { throw 'Worker container not found.' }
    Wait-DockerHealth -ContainerId $workerId -TimeoutSec 30
    $heartbeatText = Invoke-DockerOutput -DockerArgs ($compose + @('exec', '-T', 'worker', 'cat', '/tmp/jw-worker-heartbeat'))
    Write-Host "  Worker heartbeat: $heartbeatText"
    $heartbeat = $heartbeatText | ConvertFrom-Json
    if ($heartbeat.service -ne 'worker') {
        throw 'Unexpected worker heartbeat payload.'
    }

    Invoke-Docker -Title 'Stop worker gracefully' -DockerArgs ($compose + @('stop', '-t', '15', 'worker'))
    $exitCode = Invoke-DockerOutput -DockerArgs @('inspect', '--format', '{{.State.ExitCode}}', $workerId)
    if ($exitCode -ne '0') {
        throw "Worker did not stop cleanly (exit code: $exitCode)."
    }
    $workerLogs = Invoke-DockerOutput -DockerArgs @('logs', '--tail', '30', $workerId)
    if ($workerLogs -notmatch 'worker stopped') {
        throw 'Worker stop log was not found.'
    }
    Write-Host '  Worker stopped cleanly with exit code 0.'

    Invoke-Docker -Title 'Restart worker' -DockerArgs ($compose + @('up', '-d', '--wait', 'worker'))
    $workerId = Invoke-DockerOutput -DockerArgs ($compose + @('ps', '-q', 'worker'))
    Wait-DockerHealth -ContainerId $workerId -TimeoutSec 30
    Invoke-Docker -Title 'Show final service status' -DockerArgs ($compose + @('ps'))
    Write-Host "  SMOKE PASSED. Development gateway: $baseUrl"
}

function Invoke-Backend {
    $compose = New-ComposeArgs -Project 'today-meridian-test'
    try {
        Invoke-Docker -Title 'Validate Compose configuration' -DockerArgs ($compose + @('config', '--quiet'))
        Invoke-Docker -Title 'Build backend dev image' -DockerArgs ($compose + @('build', 'api'))
        Invoke-Docker -Title 'Start isolated test PostgreSQL' -DockerArgs ($compose + @('up', '-d', '--wait', 'postgres'))
        Invoke-Docker -Title 'Refuse unsafe test database' -DockerArgs ($compose + @('run', '--rm', '--no-deps', 'api', 'python', '-m', 'app.db.guard'))
        Invoke-Docker -Title 'Run backend tests (pytest)' -DockerArgs ($compose + @('run', '--rm', '--no-deps', 'api', 'pytest'))
        Write-Host '  BACKEND SUITE PASSED.'
    }
    finally {
        Stop-ComposeQuietly -DockerArgs ($compose + @('down', '--volumes', '--remove-orphans', '--timeout', '5'))
    }
}

function Invoke-Frontend {
    $compose = New-ComposeArgs -Project 'today-meridian-tools'
    try {
        Invoke-Docker -Title 'Validate Compose configuration' -DockerArgs ($compose + @('config', '--quiet'))
        Invoke-Docker -Title 'Build frontend test image' -DockerArgs ($compose + @('--profile', 'tools', 'build', 'frontend-test'))
        Invoke-Docker -Title 'Frontend type check (vue-tsc)' -DockerArgs ($compose + @('--profile', 'tools', 'run', '--rm', '--no-deps', 'frontend-test', 'npm', 'run', 'typecheck'))
        Invoke-Docker -Title 'Frontend unit tests (Vitest)' -DockerArgs ($compose + @('--profile', 'tools', 'run', '--rm', '--no-deps', 'frontend-test', 'npm', 'run', 'test:unit'))
        Invoke-Docker -Title 'Frontend production build (Vite)' -DockerArgs ($compose + @('--profile', 'tools', 'run', '--rm', '--no-deps', 'frontend-test', 'npm', 'run', 'build'))
        Write-Host '  FRONTEND SUITE PASSED.'
    }
    finally {
        Stop-ComposeQuietly -DockerArgs ($compose + @('--profile', 'tools', 'down', '--remove-orphans', '--timeout', '5'))
    }
}

function Invoke-E2E {
    $previousHttpsPort = $env:DEV_HTTPS_PORT
    $previousAdminEmail = $env:E2E_ADMIN_EMAIL
    $previousAdminPassword = $env:E2E_ADMIN_PASSWORD
    $previousAllowTestMailbox = $env:ALLOW_TEST_MAILBOX
    $env:DEV_HTTPS_PORT = '18443'
    $e2eAdminEmail = Get-DotEnvValue -Key 'E2E_ADMIN_EMAIL' -DefaultValue $script:defaultE2EAdminEmail
    if (-not $e2eAdminEmail) { $e2eAdminEmail = $script:defaultE2EAdminEmail }
    $e2eAdminPassword = Get-DotEnvValue -Key 'E2E_ADMIN_PASSWORD' -DefaultValue $script:defaultE2EAdminPassword
    if (-not $e2eAdminPassword) { $e2eAdminPassword = $script:defaultE2EAdminPassword }
    $env:E2E_ADMIN_EMAIL = $e2eAdminEmail
    $env:E2E_ADMIN_PASSWORD = $e2eAdminPassword
    $env:ALLOW_TEST_MAILBOX = '1'
    $compose = New-ComposeArgs -Project 'today-meridian-e2e'
    try {
        Invoke-Docker -Title 'Validate Compose configuration' -DockerArgs ($compose + @('config', '--quiet'))
        Invoke-Docker -Title 'Build isolated e2e stack' -DockerArgs ($compose + @('build'))
        Invoke-Docker -Title 'Build Playwright e2e image' -DockerArgs ($compose + @('--profile', 'tools', 'build', 'e2e'))
        Invoke-Docker -Title 'Start isolated PostgreSQL' -DockerArgs ($compose + @('up', '-d', '--wait', 'postgres'))
        Invoke-Docker -Title 'Run migrations on the isolated database' -DockerArgs ($compose + @('run', '--rm', '--no-deps', 'api', 'alembic', 'upgrade', 'head'))
        Invoke-Docker -Title 'Create the first administrator for e2e (synthetic test account)' -DockerArgs ($compose + @('run', '--rm', '--no-deps', '-e', "JW_BOOTSTRAP_ADMIN_PASSWORD=$e2eAdminPassword", 'api', 'python', '-m', 'app.cli.bootstrap_admin', '--email', $e2eAdminEmail))
        Invoke-Docker -Title 'Start isolated API, Worker and gateway' -DockerArgs ($compose + @('up', '-d', '--wait', 'api', 'worker', 'caddy'))
        Invoke-Docker -Title 'Run Playwright end-to-end tests' -DockerArgs ($compose + @('--profile', 'tools', 'run', '--rm', '--no-deps', 'e2e'))
        Write-Host '  E2E SUITE PASSED.'
    }
    finally {
        Stop-ComposeQuietly -DockerArgs ($compose + @('--profile', 'tools', 'down', '--volumes', '--remove-orphans', '--timeout', '5'))
        if ($null -eq $previousHttpsPort) {
            Remove-Item Env:DEV_HTTPS_PORT -ErrorAction SilentlyContinue
        }
        else {
            $env:DEV_HTTPS_PORT = $previousHttpsPort
        }
        if ($null -eq $previousAdminEmail) {
            Remove-Item Env:E2E_ADMIN_EMAIL -ErrorAction SilentlyContinue
        }
        else {
            $env:E2E_ADMIN_EMAIL = $previousAdminEmail
        }
        if ($null -eq $previousAdminPassword) {
            Remove-Item Env:E2E_ADMIN_PASSWORD -ErrorAction SilentlyContinue
        }
        else {
            $env:E2E_ADMIN_PASSWORD = $previousAdminPassword
        }
        if ($null -eq $previousAllowTestMailbox) {
            Remove-Item Env:ALLOW_TEST_MAILBOX -ErrorAction SilentlyContinue
        }
        else {
            $env:ALLOW_TEST_MAILBOX = $previousAllowTestMailbox
        }
    }
}

try {
    Assert-Environment
    switch ($Suite) {
        'smoke' { Invoke-Smoke }
        'backend' { Invoke-Backend }
        'frontend' { Invoke-Frontend }
        'e2e' { Invoke-E2E }
        'all' {
            Invoke-Smoke
            Invoke-Backend
            Invoke-Frontend
            Invoke-E2E
        }
    }
    Write-Host ''
    Write-Host "VERIFY PASSED: $Suite" -ForegroundColor Green
    exit 0
}
catch {
    Write-Host ''
    Write-Host "VERIFY FAILED: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
