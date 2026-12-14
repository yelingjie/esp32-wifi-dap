param([switch]$Flash, [string]$Port = 'COM3', [int]$Baud = 115200)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:ESP_IDF_VERSION = '6.1'
$env:IDF_TOOLS_PATH = 'C:\Espressif\tools'
$env:IDF_PATH = 'C:\esp\v6.1\esp-idf'
$env:IDF_PYTHON_ENV_PATH = 'C:\Espressif\tools\python\v6.1\venv'
$env:IDF_CCACHE_ENABLE = '0'
$env:ESP_ROM_ELF_DIR = 'C:\Espressif\tools\esp-rom-elfs\20241011'
$toolRoot = $env:IDF_TOOLS_PATH
$toolDirs = @(
    "$toolRoot\cmake\4.0.3\bin",
    "$toolRoot\ninja\1.12.1",
    "$toolRoot\xtensa-esp-elf\esp-15.2.0_20251204\xtensa-esp-elf\bin",
    "$env:IDF_PYTHON_ENV_PATH\Scripts"
)
$env:PATH = ($toolDirs -join ';') + ';' + $env:PATH
$pythonPath = Join-Path $env:IDF_PYTHON_ENV_PATH 'Scripts\python.exe'
$idfScript = Join-Path $env:IDF_PATH 'tools\idf.py'
Push-Location (Join-Path $PSScriptRoot '..\firmware')
try {
    & $pythonPath $idfScript build
    if ($LASTEXITCODE -ne 0) { throw 'Firmware build failed' }
    if ($Flash) {
        & $pythonPath $idfScript -p $Port -b $Baud flash
        if ($LASTEXITCODE -ne 0) { throw 'Flashing failed' }
    }
} finally { Pop-Location }
