$ErrorActionPreference = 'Stop'
$modelRoot = Join-Path $PSScriptRoot '../.creatorpilot-models'

function Save-ModelFiles($repository, $revision, $directory, $files) {
    $target = Join-Path $modelRoot $directory
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    foreach ($file in $files) {
        $destination = Join-Path $target ($file -replace '^ct2-int8/', '')
        if (Test-Path -LiteralPath $destination -PathType Leaf) { continue }
        Write-Host "Downloading $repository/$file"
        curl.exe --fail --location --retry 2 --silent --show-error --connect-timeout 20 --max-time 900 --output "$destination.part" "https://huggingface.co/$repository/resolve/$revision/${file}?download=true"
        if ($LASTEXITCODE -ne 0) { throw "Model download failed for $file" }
        Move-Item -LiteralPath "$destination.part" -Destination $destination
    }
}

Save-ModelFiles 'udgamlabs/Paar-en-te' 'd60348fd793a3f0bf7af73b8773953c651650064' 'paar-en-te' @(
    'LICENSE', 'NOTICE', 'ct2-int8/config.json', 'ct2-int8/model.bin', 'ct2-int8/shared_vocabulary.json', 'ct2-int8/source.spm'
)
Save-ModelFiles 'Systran/faster-whisper-base' 'ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66' 'whisper-base' @(
    'README.md', 'config.json', 'model.bin', 'tokenizer.json', 'vocabulary.txt'
)
Save-ModelFiles 'ukta-app/whisper-telugu-ct2' 'bbe04da' 'whisper-telugu' @(
    'README.md', 'config.json', 'tokenizer.json', 'vocabulary.json', 'preprocessor_config.json', 'model.bin'
)
