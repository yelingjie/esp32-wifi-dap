import socket
import subprocess
import time

import pytest

from host.backends import OpenOcdBackend, find_openocd


def test_actual_openocd_tcl_rpc_error_and_memory_parsing():
    executable = find_openocd()
    if executable is None:
        pytest.skip('OpenOCD is not installed')
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1', 0))
        port = reserve.getsockname()[1]
    # Dummy adapter: the test never accesses a real probe or target.
    process = subprocess.Popen([str(executable), '-c', 'adapter driver dummy',
                               '-c', 'bindto 127.0.0.1', '-c', f'tcl port {port}',
                               '-c', 'gdb port disabled', '-c', 'telnet port disabled',
                               '-c', 'proc jtag_init {} {}', '-c', 'init'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    backend = OpenOcdBackend.__new__(OpenOcdBackend)
    backend.process = process
    backend.sock = None
    try:
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            try:
                backend.sock=socket.create_connection(('127.0.0.1',port),timeout=.2)
                break
            except OSError:
                time.sleep(.05)
        assert backend.sock is not None
        backend.sock.settimeout(2)
        assert backend.command('expr {3 + 4}') == '7'
        with pytest.raises(RuntimeError,match='invalid command'):
            backend.command('definitely_not_a_command')
        backend.command('proc read_memory {address width count} {return {42 43 44 45}}')
        assert backend.read(0x20000000,4) == b'*+,-'
    finally:
        backend.close()


def test_flash_sequence_uses_machine_readable_bank_list(tmp_path):
    path = tmp_path / 'firmware.bin'
    path.write_bytes(b'\x01\x02\x03\x04')
    backend = OpenOcdBackend.__new__(OpenOcdBackend)
    commands = []
    def command(text):
        commands.append(text)
        return '{name test.flash base 0x08000000}' if text == 'flash list' else ''
    backend.command = command
    stages = []
    assert backend.program(path,0x08000000,False,stages.append) == 4
    assert stages == [0.08, 0.15, 0.8, 0.98]
    assert commands[0] == 'flash list'
    assert commands[1] == 'reset init'
    assert commands[2].startswith('flash write_image erase ')
    assert commands[3].startswith('verify_image ')


def test_flash_failure_reports_ram_address(tmp_path):
    path = tmp_path / 'demo.bin'
    path.write_bytes(b'demo')
    backend = OpenOcdBackend.__new__(OpenOcdBackend)

    def command(text):
        if text.startswith('flash write_image'):
            backend.last_error = 'Failed to write memory at 0x2000044c'
            raise RuntimeError('auto erase enabled')
        return 'bank'
    backend.command = command
    stages = []
    with pytest.raises(RuntimeError, match='0x2000044c'):
        backend.program(path, 0x08000000, True, stages.append)
    assert stages == [0.08, 0.15]
