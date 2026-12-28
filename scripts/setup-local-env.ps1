$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$destination = Join-Path $root '.env'
if (Test-Path -LiteralPath $destination) {
    Write-Host 'The existing .env was preserved.'
    return
}

function New-LocalKey {
    $bytes = New-Object byte[] 32
    $random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $random.GetBytes($bytes)
        return [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')
    }
    finally {
        $random.Dispose()
    }
}

$template = [IO.File]::ReadAllText((Join-Path $root '.env.example'))
$content = $template -replace '(?m)^CP_OWNER_KEY=(?=\r?$)', ('CP_OWNER_KEY=' + (New-LocalKey))
$content = $content -replace '(?m)^CP_YOUTUBE_TOKEN_KEY=(?=\r?$)', ('CP_YOUTUBE_TOKEN_KEY=' + (New-LocalKey))
$stream = [IO.File]::Open($destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
try {
    $bytes = [Text.Encoding]::UTF8.GetBytes($content)
    $stream.Write($bytes, 0, $bytes.Length)
}
finally {
    $stream.Dispose()
}
Write-Host 'Created .env with a local owner key and a YouTube token encryption key.'
