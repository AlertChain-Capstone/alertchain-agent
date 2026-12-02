# Build the reviewed frontend ZIP locally. Run from any directory.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location $root
$previousLogin = $env:VITE_SANDBOX_LOGIN
try {
    $env:VITE_SANDBOX_LOGIN = 'true'
    $stage = Join-Path $root ('test-results/web-' + [guid]::NewGuid())
    & npm.cmd run build -- --outDir $stage
    if ($LASTEXITCODE) { throw 'Hosted build failed' }
    Copy-Item -LiteralPath infra/frontend/web.py -Destination (Join-Path $stage 'web.py')
    New-Item -ItemType Directory -Force dist | Out-Null
    @"
import sys, zipfile
from pathlib import Path
stage = Path(sys.argv[1])
with zipfile.ZipFile('dist/sandbox-web.zip', 'w', zipfile.ZIP_DEFLATED) as bundle:
    for file in stage.rglob('*'):
        if file.is_file():
            name = file.relative_to(stage).as_posix()
            bundle.write(file, name if name == 'web.py' else 'public/' + name)
"@ | python - $stage
    if ($LASTEXITCODE) { throw 'Packaging failed' }
} finally {
    [Environment]::SetEnvironmentVariable('VITE_SANDBOX_LOGIN', $previousLogin)
    Pop-Location
}
