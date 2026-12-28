<#
  Розгортання DeskPick однією командою (Windows PowerShell 5.1 / PowerShell 7).
    .\deploy.ps1          – створити .env (за потреби), зібрати образи й запустити систему
    .\deploy.ps1 -Test    – те саме + перевірка розгорнутої системи
    .\deploy.ps1 -Reset   – видалити всі дані й сертифікати та розгорнути заново
  Якщо запуск скриптів заборонено: powershell -ExecutionPolicy Bypass -File .\deploy.ps1
#>
param([switch]$Reset, [switch]$Test)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Invoke-Docker {
    # Запускає docker з аргументами й зупиняє скрипт, якщо команда завершилася з помилкою.
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "Команда 'docker $($args -join ' ')' завершилася з кодом $LASTEXITCODE" }
}

function New-Secret([int]$Bytes) {
    # Криптографічно стійкий випадковий рядок (base64url).
    $data = New-Object byte[] $Bytes
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($data)
    return [Convert]::ToBase64String($data).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

# У Windows PowerShell 5.1 перенаправлений stderr зовнішньої програми може стати помилкою – тимчасово вимикаємо Stop.
$ErrorActionPreference = "Continue"
& docker info *> $null
$dockerReady = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = "Stop"
if (-not $dockerReady) { throw "Docker не запущено: відкрийте Docker Desktop і дочекайтеся статусу Running" }

if ($Reset) {
    Invoke-Docker compose --profile test down -v --remove-orphans
    if (Test-Path certs) { Remove-Item -Recurse -Force certs }
}

if (-not (Test-Path .env)) {
    $text = (Get-Content .env.example -Raw -Encoding UTF8) `
        -replace '(?m)^POSTGRES_PASSWORD=.*$', "POSTGRES_PASSWORD=$(New-Secret 24)" `
        -replace '(?m)^JWT_SECRET=.*$', "JWT_SECRET=$(New-Secret 48)" `
        -replace '(?m)^ADMIN_PASSWORD=.*$', "ADMIN_PASSWORD=Dp-$(New-Secret 12)"
    # UTF-8 без BOM і з LF: так .env однаково читає docker compose на будь-якій системі.
    [System.IO.File]::WriteAllText((Join-Path $PSScriptRoot ".env"), ($text -replace "`r`n", "`n"),
                                   (New-Object System.Text.UTF8Encoding $false))
    Write-Host "Створено .env з випадковими паролями"
}

Invoke-Docker compose up -d --build
Invoke-Docker compose logs --no-log-prefix provision

$envValues = @{}
Get-Content .env -Encoding UTF8 | Where-Object { $_ -match '^\s*([A-Z_]+)=(.*)$' } |
    ForEach-Object { $envValues[$Matches[1]] = $Matches[2] }
$port = if ($envValues["HTTPS_PORT"]) { $envValues["HTTPS_PORT"] } else { "443" }

Write-Host ""
Write-Host "DeskPick розгорнуто:" -ForegroundColor Green
Write-Host "  Swagger UI:      https://localhost:$port/docs"
Write-Host "  Адміністратор:   $($envValues['ADMIN_EMAIL']) / $($envValues['ADMIN_PASSWORD'])"
Write-Host "  Сертифікат CA:   $(Join-Path $PSScriptRoot 'certs\ca.crt')"
Write-Host "  Журнал робота:   docker compose logs -f robot"
Write-Host "  Локальний API:   docker compose exec robot deskpick-iot api get /status"
Invoke-Docker compose ps

if ($Test) {
    Invoke-Docker compose run --rm smoke
}
