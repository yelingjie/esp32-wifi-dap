param(
    [switch]$RegisterCodex,
    [ValidateRange(1,65535)][int]$Port = 8765,
    [string]$Files = (Join-Path $PSScriptRoot '..\esp32\examples\stm32\three_phase')
)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$entry = Join-Path $PSScriptRoot 'dap_mcp.py'
if (!(Test-Path -LiteralPath $python)) {
    python -m venv (Join-Path $PSScriptRoot '.venv')
    if ($LASTEXITCODE) { throw 'Could not create venv' }
}
& $python -m pip install --disable-pip-version-check -r (Join-Path $PSScriptRoot 'requirements.txt') -r (Join-Path $PSScriptRoot 'requirements-mcp.txt')
if ($LASTEXITCODE) { throw 'MCP dependency installation failed' }
if ($RegisterCodex) {
    if (!(Test-Path -LiteralPath $Files -PathType Container)) { throw 'Select an existing firmware directory with -Files' }
    $root = (Resolve-Path -LiteralPath $Files).Path
    codex mcp add esp32-wifi-dap --env "DAP_SERVER_PORT=$Port" --env "DAP_MCP_FILES=$root" -- $python -X utf8 $entry
    if ($LASTEXITCODE) { throw 'Codex MCP registration failed' }
} else {
    Write-Output "Command: $python"
    Write-Output "Arguments: -X utf8 $entry"
}
