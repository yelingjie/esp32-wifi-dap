"""Read-only, chunked full-flash backup. Run in an environment with esptool."""
import argparse
import hashlib
import struct
import time
from pathlib import Path

import esptool
from esptool.cmds import attach_flash, read_flash


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', default='COM3')
    parser.add_argument('--baud', type=int, default=115200)
    parser.add_argument('--output', default='runtime/backups/esp32_before_dap_20261212.bin')
    args = parser.parse_args()
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SystemExit('Backup already exists; refusing to overwrite it')
    part = path.with_suffix('.part')
    completed = part.stat().st_size if part.exists() else 0
    if completed % 0x20000 or completed > 0x400000:
        raise SystemExit('Partial backup has an invalid size')
    digest = hashlib.md5(part.read_bytes() if completed else b'')
    for offset in range(completed, 0x400000, 0x20000):
        for attempt in range(3):
            device = None
            try:
                device = esptool.detect_chip(args.port, 115200)
                device = device.run_stub()
                device.change_baud(args.baud)
                attach_flash(device)
                # Limit the stub's read window to one frame for USB/UART bridges.
                check = device.check_command
                def limited_check(*values, **kwargs):
                    if len(values) > 2 and values[1] == device.ESP_CMDS['READ_FLASH']:
                        values = list(values)
                        values[2] = values[2][:12] + struct.pack('<I', 1)
                    return check(*values, **kwargs)
                device.check_command = limited_check
                if offset == completed and completed:
                    if device.flash_md5sum(0, completed).lower() != digest.hexdigest():
                        raise RuntimeError('Partial backup MD5 mismatch')
                block = read_flash(device, offset, 0x20000, no_progress=True)
                if len(block) != 0x20000:
                    raise RuntimeError('Incomplete backup block')
                with part.open('ab') as stream:
                    stream.write(block)
                digest.update(block)
                print(f'Backup {offset + len(block):#x} / 0x400000', flush=True)
                break
            except (esptool.FatalError, OSError) as error:
                print(f'Read attempt {attempt + 1} failed: {error}', flush=True)
                if attempt == 2:
                    raise
            finally:
                if device is not None:
                    device.hard_reset()
                    device._port.close()
            time.sleep(0.2)
    device = esptool.detect_chip(args.port, 115200)
    try:
        device = device.run_stub()
        attach_flash(device)
        target_digest = device.flash_md5sum(0, 0x400000).lower()
        if target_digest != digest.hexdigest():
            raise RuntimeError('Full flash backup MD5 mismatch')
        part.replace(path)
        print('Backup verified:', path, digest.hexdigest(), flush=True)
    finally:
        device.hard_reset()
        device._port.close()


if __name__ == '__main__':
    main()
