param([string]$Compiler, [string]$PublicKey)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
& npm.cmd run build
if ($LASTEXITCODE) { exit $LASTEXITCODE }
$pyInstallerArgs = @(
    '-m', 'PyInstaller', '--noconfirm', '--onedir', '--name', 'Gaojian',
    '--distpath', 'build\bundle', '--workpath', 'build\pyinstaller', '--specpath', 'build',
    '--add-data', "$((Resolve-Path -LiteralPath 'dist').Path):dist", '--collect-data', 'tzdata',
    '--collect-all', 'playwright', '--collect-data', 'faster_whisper', '--collect-binaries', 'ctranslate2',
    '--copy-metadata', 'ctranslate2', '--copy-metadata', 'onnxruntime'
)
if ($PublicKey) {
    $resolvedKey = (Resolve-Path -LiteralPath $PublicKey).Path
    if ((Split-Path -Leaf $resolvedKey) -ne 'issuer.pub') { throw 'Name the public key issuer.pub.' }
    $pyInstallerArgs += @('--add-data', "$($resolvedKey):.")
}
& .\.venv\Scripts\python.exe @pyInstallerArgs (Join-Path (Get-Location) 'launch.py')
if ($LASTEXITCODE) { exit $LASTEXITCODE }
if ($Compiler) {
    & $Compiler (Join-Path $PSScriptRoot 'installer.iss')
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
