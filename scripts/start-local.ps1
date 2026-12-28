param([switch]$PrivateYouTube)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    if (-not (Test-Path -LiteralPath '.env' -PathType Leaf)) {
        & (Join-Path $PSScriptRoot 'setup-local-env.ps1')
    }
    $compose = @('compose', '--env-file', '.env', '-p', 'creatorpilot-media',
                 '-f', 'compose.yaml', '-f', 'compose.media.yaml')
    if ($PrivateYouTube) {
        $compose += @('-f', 'compose.youtube.yaml')
    }
    & docker @compose config --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Check the required settings in your local .env file.' }
    & docker info --format '{{.OSType}}' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop in Linux containers mode.' }
    & (Join-Path $PSScriptRoot 'download-media-models.ps1')
    & docker @compose up --build -d --wait
    if ($LASTEXITCODE -ne 0) { throw 'Docker could not start CreatorPilot.' }
    Write-Host 'Open http://127.0.0.1:8001 and sign in with CP_OWNER_KEY from .env.'
}
finally {
    Pop-Location
}
