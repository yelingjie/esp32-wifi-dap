$ErrorActionPreference = 'Stop'
$compiler = Get-Command arm-none-eabi-gcc -ErrorAction SilentlyContinue
if ($compiler) {
    $compilerPath = $compiler.Source
} else {
    $compilerPath = Join-Path $env:USERPROFILE 'AppData/Local/Temp/mdk-linkage-validation-20261114/bin/arm-none-eabi-gcc.exe'
}
Push-Location "$PSScriptRoot/three_phase"
try {
    & $compilerPath -mcpu=cortex-m4 -mthumb -mfloat-abi=soft -O2 -gdwarf-4 -nostartfiles --specs=nosys.specs -T ram.ld three_phase.c -lm -o three_phase.axf
    if ($LASTEXITCODE) { throw 'STM32 build failed' }
    $objcopy = Join-Path (Split-Path $compilerPath) 'arm-none-eabi-objcopy.exe'
    & $compilerPath -mcpu=cortex-m4 -mthumb -mfloat-abi=soft -O2 -gdwarf-4 -nostartfiles --specs=nosys.specs -DFLASH_DEMO -T flash.ld flash.c three_phase.c -lm -o f405_rtt.axf
    if ($LASTEXITCODE) { throw 'STM32 Flash build failed' }
    & $objcopy -O binary f405_rtt.axf f405_rtt.bin
    if ($LASTEXITCODE) { throw 'STM32 binary export failed' }
    & $objcopy -O ihex f405_rtt.axf f405_rtt.hex
    if ($LASTEXITCODE) { throw 'STM32 HEX export failed' }
} finally {
    Pop-Location
}
