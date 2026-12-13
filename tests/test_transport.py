import socket
import socketserver
import struct
import threading

import pytest

from host.transport import HEADER, Relay, make_pyocd_probe, probe_info, read_frame, write_frame


def test_fragmented_header_and_payload():
    a, b = socket.socketpair()
    packet = HEADER.pack(b'DAP\0', 4, 2, 0) + b'test'
    def send():
        for byte in packet:
            a.sendall(bytes([byte]))
        a.close()
    threading.Thread(target=send).start()
    with b:
        assert read_frame(b, 2) == b'test'


@pytest.mark.parametrize('magic,size,kind,reserved', [(b'BAD!', 1, 2, 0), (b'DAP\0', 0, 2, 0),
                          (b'DAP\0', 1025, 2, 0), (b'DAP\0', 1, 1, 0), (b'DAP\0', 1, 2, 1)])
def test_reject_bad_headers(magic, size, kind, reserved):
    a, b = socket.socketpair()
    with a, b:
        a.sendall(HEADER.pack(magic, size, kind, reserved))
        with pytest.raises(ValueError):
            read_frame(b, 2)


@pytest.fixture
def mock_probe():
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            try:
                while True:
                    data = read_frame(self.request, 1)
                    command = data[0]
                    if command == 0:
                        info = {1:b'Test\0', 2:b'Mock DAP\0', 3:b'0001\0', 4:b'2.1.0\0',
                                9:b'1.0\0', 0xf0:b'\x01', 0xfe:b'\x08', 0xff:b'\x00\x04'}
                        payload = info.get(data[1], b'')
                        reply = bytes([0, len(payload)]) + payload
                    elif command == 2:
                        reply = bytes([2, 1])
                    elif command == 5:
                        reply = bytes([5, data[2], 1]) + struct.pack('<I', 0x2ba01477) * data[2]
                    elif command == 6:
                        count = int.from_bytes(data[2:4], 'little')
                        reply = bytes([6]) + data[2:4] + b'\x01' + struct.pack('<I', 0x2ba01477) * count
                    else:
                        reply = bytes([command, 0])
                    write_frame(self.request, reply, 2)
            except (OSError, ConnectionError):
                pass
    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = True
    server = Server(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address
    server.shutdown()
    server.server_close()
    thread.join()


def test_relay_round_trip_and_single_owner(mock_probe):
    relay = Relay(*mock_probe)
    try:
        assert probe_info('127.0.0.1', relay.local_port)['product'] == 'Mock DAP'
        assert relay.owner.acquire(timeout=2)
        try:
            with socket.create_connection(('127.0.0.1', relay.local_port), timeout=2) as client:
                client.settimeout(2)
                assert client.recv(1) == b''
        finally:
            relay.owner.release()
    finally:
        relay.close()


def test_pyocd_tcp_interface_negotiates_and_reads_dp(mock_probe):
    from pyocd.core.session import Session
    from pyocd.probe.debug_probe import DebugProbe
    probe = make_pyocd_probe(*mock_probe)
    session = Session(probe, auto_open=False, options={'target_override': 'cortex_m', 'cmsis_dap.limit_packets': True})
    try:
        probe.open()
        probe.connect(DebugProbe.Protocol.SWD)
        assert probe.read_dp(0) == 0x2ba01477
        probe.disconnect()
    finally:
        probe.close()
        session.close()


def test_relay_advertises_one_packet_even_if_probe_supports_eight(mock_probe):
    relay = Relay(*mock_probe)
    try:
        with socket.create_connection(('127.0.0.1', relay.local_port), timeout=2) as client:
            write_frame(client, b'\x00\xfe', 1)
            assert read_frame(client, 2) == b'\x00\x01\x01'
            write_frame(client, b'\x00\xff', 1)
            assert read_frame(client, 2) == b'\x00\x02\x00\x04'
    finally:
        relay.close()
