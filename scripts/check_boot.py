"""Reset the ESP32 normally and save its UART boot log (no flash writes)."""
import argparse
from pathlib import Path
import time

import serial


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', default='COM3')
    parser.add_argument('--seconds', type=float, default=8)
    args = parser.parse_args()
    port = serial.Serial()
    port.port, port.baudrate, port.timeout = args.port, 115200, 0.2
    port.rts = False
    port.dtr = False
    port.open()
    try:
        port.rts = True
        time.sleep(0.12)
        port.reset_input_buffer()
        port.rts = False
        deadline = time.monotonic() + args.seconds
        data = bytearray()
        while time.monotonic() < deadline:
            data.extend(port.read(port.in_waiting or 1))
    finally:
        port.close()
    path = Path('runtime/esp32_boot.log')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    text = data.decode('utf-8', errors='replace')
    print('\n'.join(text.splitlines()[-45:]))
    if 'cmsis_dap_tcp 1:' not in text or 'AP: ESP32-DAP-' not in text:
        raise SystemExit('Expected probe startup messages were not found')


if __name__ == '__main__':
    main()
