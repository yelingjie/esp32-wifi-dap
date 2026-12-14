from pathlib import Path

from pyocd.core.target import Target

from host.axf import inspect_axf
from host.images import image_segments


def load_wave(target):
    image = Path(__file__).resolve().parents[2] / 'esp32/examples/stm32/three_phase/three_phase.axf'
    if not image.is_file():
        raise ValueError('请将 esp32 与 server 并排放置，运行 esp32/examples/stm32/build.ps1 生成演示固件')
    segments = image_segments(image)
    metadata = inspect_axf(image)
    entry = metadata['entry'] & ~1
    if not all(0x20010000 <= addr and addr + len(data) <= 0x2001f000 for addr, data in segments):
        raise ValueError('演示固件超出 SRAM 范围')
    if not any(addr <= entry < addr + len(data) for addr, data in segments):
        raise ValueError('演示程序入口无效')
    symbols = {item['name']: item for item in metadata['symbols']}
    channels = []
    for name in ('phase_a', 'phase_b', 'phase_c'):
        symbol = symbols[name]
        if symbol['format'] != 'f32' or not 0x20010000 <= symbol['address'] <= 0x2001effc:
            raise ValueError('三相变量类型或位置无效')
        channels.append(dict(name=name, address=symbol['address'], type='f32'))
    if target.read32(0xe0042000) & 0xfff != 0x413:
        raise ValueError('目标设备 ID 与 STM32F405 不符')
    reset = Target.ResetType.SYSRESETREQ
    try:
        target.reset_and_halt(reset)
        for addr, data in segments:
            target.write_memory_block8(addr, data)
            target.flush()
            if bytes(target.read_memory_block8(addr, len(data))) != data:
                raise RuntimeError('演示固件 RAM 回读校验失败')
        for register, value in [('primask', 1), ('control', 0), ('msp', 0x20020000),
                                ('xpsr', 1 << 24), ('pc', entry)]:
            target.write_core_register(register, value)
        target.resume()
        return channels
    except Exception:
        target.reset(reset)
        raise
