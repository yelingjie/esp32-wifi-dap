param([ValidateRange(1,65535)][int]$Port, [ValidateRange(1,65535)][int]$DevicePort)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$pythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    python -m venv .venv
}
if (-not (Test-Path '.venv/Lib/site-packages/cryptography') -or
    -not (Test-Path '.venv/Lib/site-packages/pyocd')) {
    & $pythonPath -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
}
$env:PYTHONUTF8 = '1'
$options = @()
if ($PSBoundParameters.ContainsKey('Port')) { $options = @('--port', $Port) }
if ($PSBoundParameters.ContainsKey('DevicePort')) { $options += @('--device-port', $DevicePort) }
& $pythonPath -m host.server @options
