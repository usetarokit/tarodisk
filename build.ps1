param(
    [string]$PythonExe = 'python',
    [string]$Workspace = $PSScriptRoot,
    [string]$InnoCompiler,
    [switch]$RequireInstaller
)

$ErrorActionPreference = 'Stop'
$Workspace = [IO.Path]::GetFullPath($Workspace)
$PythonExe = (Get-Command $PythonExe -ErrorAction Stop).Source
Set-Location $PSScriptRoot

$versionMatch = Select-String -LiteralPath 'app.py' -Pattern "^VERSION\s*=\s*'(0\.3\.\d+)'$"
if (-not $versionMatch) { throw 'Expected a 0.3.x version in app.py.' }
$version = $versionMatch.Matches[0].Groups[1].Value

$frontend = Join-Path $PSScriptRoot 'frontend'
if (-not (Test-Path -LiteralPath (Join-Path $frontend 'package-lock.json') -PathType Leaf)) {
    throw 'Frontend package-lock.json is missing. Build the frontend with its committed lockfile.'
}
$npm = Get-Command npm -ErrorAction SilentlyContinue
if (-not $npm) { throw 'Node.js/npm is required to build the frontend.' }
Push-Location $frontend
try {
    & $npm.Source ci
    if ($LASTEXITCODE -ne 0) { throw 'Frontend npm ci failed.' }
    & $npm.Source run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend production build failed.' }
} finally {
    Pop-Location
}
if (-not (Test-Path -LiteralPath (Join-Path $frontend 'dist') -PathType Container)) {
    throw 'Frontend build did not produce frontend/dist.'
}

if (-not $InnoCompiler) {
    $InnoCompiler = (Get-Command iscc -ErrorAction SilentlyContinue).Source
}
if (-not $InnoCompiler) {
    $innoRoots = @(
        $env:ProgramFiles
        [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
        (Join-Path $env:LOCALAPPDATA 'Programs')
    ) | Where-Object { $_ }
    $InnoCompiler = foreach ($subPath in @('Inno Setup 7\ISCC.exe', 'Inno Setup 6\ISCC.exe')) {
        foreach ($root in $innoRoots) {
            Join-Path $root $subPath
        }
    }
    $InnoCompiler = $InnoCompiler | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if ($RequireInstaller -and -not $InnoCompiler) { throw 'Inno Setup compiler not found.' }

Write-Host "Building TaroKit Disk Inspector $version"
$cargoCmd = Get-Command cargo -ErrorAction SilentlyContinue
if (-not $cargoCmd) {
    $fallbackCargo = Join-Path $env:USERPROFILE '.cargo\bin\cargo.exe'
    if (Test-Path -LiteralPath $fallbackCargo -PathType Leaf) {
        $cargoExe = $fallbackCargo
    } else {
        throw 'Rust cargo compiler not found.'
    }
} else {
    $cargoExe = $cargoCmd.Source
}
& $cargoExe build --release --locked --manifest-path 'native\tarodisk-scanner\Cargo.toml'
if ($LASTEXITCODE -ne 0) { throw 'Native Rust scanner build failed.' }
& $cargoExe test --release --locked --manifest-path 'native\tarodisk-scanner\Cargo.toml'
if ($LASTEXITCODE -ne 0) { throw 'Native Rust scanner tests failed.' }
$scannerBin = Join-Path $PSScriptRoot 'native\tarodisk-scanner\target\release\tarodisk-scanner.exe'
if (-not (Test-Path -LiteralPath $scannerBin -PathType Leaf)) {
    throw "Expected native scanner executable at $scannerBin"
}

& $PythonExe -c "import importlib.metadata, struct, sys; assert sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8; import blake3, webview, clr_loader; assert importlib.metadata.version('pywebview') == '6.2.1'"
if ($LASTEXITCODE -ne 0) { throw 'Use Windows x64 Python 3.12 with hashed requirements-build.txt installed.' }
& $PythonExe check_i18n.py
if ($LASTEXITCODE -ne 0) { throw 'i18n check failed.' }
& $PythonExe -m unittest discover -s tests
if ($LASTEXITCODE -ne 0) { throw 'Regression tests failed.' }

$dist = Join-Path $Workspace 'dist'
$work = Join-Path $Workspace 'build'
$release = Join-Path $Workspace 'release'
New-Item -ItemType Directory -Force -Path $release | Out-Null
$hashList = Join-Path $release "SHA256SUMS-$version.txt"
Remove-Item -LiteralPath $hashList -Force -ErrorAction SilentlyContinue

& $PythonExe -m PyInstaller --clean --noconfirm --distpath $dist --workpath $work disk-inspector.spec
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }

$bundle = Join-Path $dist 'TaroKitDiskInspector'
Copy-Item -LiteralPath (Join-Path $Workspace 'LICENSE') -Destination $bundle -Force
$portable = Join-Path $release "TaroKit-DiskInspector-Portable-$version.zip"
Compress-Archive -Path (Join-Path $bundle '*') -DestinationPath $portable -CompressionLevel Optimal -Force
$artifacts = @($portable)

if ($InnoCompiler) {
    & $InnoCompiler "/DAppVersion=$version" "/DBundleDir=$bundle" "/O$release" 'installer.iss'
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup compilation failed.' }
    $artifacts += Join-Path $release "TaroKit-DiskInspector-Setup-$version.exe"
} else {
    Write-Host 'Inno Setup compiler unavailable. Built the portable ZIP.'
}

$hashes = foreach ($artifact in $artifacts) {
    $hash = Get-FileHash -LiteralPath $artifact -Algorithm SHA256
    '{0} *{1}' -f $hash.Hash.ToLowerInvariant(), (Split-Path $artifact -Leaf)
}
$hashes | Set-Content -LiteralPath $hashList -Encoding ascii
Write-Host "Build complete. Artifacts and SHA-256 hashes: $release"
