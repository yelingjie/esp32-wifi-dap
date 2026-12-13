"""OpenOCD-compatible CMSIS-DAP TCP framing and local single-owner relay."""
import socket
import socketserver
import struct
import threading

HEADER = struct.Struct('<4sHBB')
MAX_PACKET = 1024


def recv_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part:
            raise ConnectionError('探针连接已关闭')
        data.extend(part)
    return bytes(data)


def read_frame(sock, packet_type):
    magic, length, kind, reserved = HEADER.unpack(recv_exact(sock, HEADER.size))
    if magic != b'DAP\x00' or kind != packet_type or reserved or not 0 < length <= MAX_PACKET:
        raise ValueError('无效的 CMSIS-DAP TCP 数据包')
    return recv_exact(sock, length)


def write_frame(sock, data, packet_type):
    data = bytes(data)
    if not 0 < len(data) <= MAX_PACKET:
        raise ValueError('CMSIS-DAP 数据包长度超限')
    sock.sendall(HEADER.pack(b'DAP\x00', len(data), packet_type, 0) + data)


class Relay:
    """Only one debugger may own SWD. Other connections are rejected."""
    def __init__(self, host, port, link=None):
        self.link = link
        self.owner = threading.Lock()
        self.host, self.port = host, port
        self.clients = set()
        self.guard = threading.Lock()
        relay = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                if not relay.owner.acquire(blocking=False):
                    return
                remote = None
                try:
                    if not link:
                        remote = socket.create_connection((host, port), timeout=5)
                        remote.settimeout(30)
                        remote.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    with relay.guard:
                        relay.clients.add(self.request)
                        if remote:
                            relay.clients.add(remote)
                    self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    while True:
                        request = read_frame(self.request, 1)
                        if link:
                            response = link.exchange(b'\x01' + request)
                        else:
                            write_frame(remote, request, 1)
                            response = read_frame(remote, 2)
                        # DAP_Info(Packet Count): this synchronous relay has one in-flight slot.
                        if request[:2] == b'\x00\xfe' and response[:2] == b'\x00\x01' and len(response) == 3:
                            response = b'\x00\x01\x01'
                        write_frame(self.request, response, 2)
                except (OSError, ValueError, ConnectionError):
                    pass
                finally:
                    with relay.guard:
                        relay.clients.discard(self.request)
                        relay.clients.discard(remote)
                    if remote:
                        remote.close()
                    relay.owner.release()

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(('127.0.0.1', 0), Handler)
        self.local_port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        with self.guard:
            for sock in self.clients:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()
        self.server.server_close()
        self.thread.join(timeout=2)
        if self.link and not self.link.closed.is_set():
            try:
                self.link.exchange(b'\x02')
            except ConnectionError:
                pass


def probe_info(host, port):
    result = {}
    with socket.create_connection((host, port), timeout=5) as sock:
        sock.settimeout(5)
        for name, code in [('vendor', 1), ('product', 2), ('serial', 3), ('version', 4)]:
            write_frame(sock, bytes([0, code]), 1)
            data = read_frame(sock, 2)
            if len(data) < 2 or data[0] != 0 or len(data) < 2 + data[1]:
                raise ValueError('DAP_Info 响应损坏')
            result[name] = data[2:2 + data[1]].rstrip(b'\0').decode('utf-8', errors='replace')
    return result


def make_pyocd_probe(host, port):
    from pyocd.probe.pydapaccess.interface.interface import Interface
    from pyocd.probe.pydapaccess.dap_access_cmsis_dap import DAPAccessCMSISDAP
    from pyocd.probe.cmsis_dap_probe import CMSISDAPProbe

    class TcpInterface(Interface):
        def __init__(self):
            super().__init__()
            self.vendor_name = 'ESP32'
            self.product_name = 'WiFi CMSIS-DAP'
            self.serial_number = f'tcp:{host}:{port}'
            self.sock = None

        @property
        def is_bulk(self):
            return True

        def open(self):
            self.sock = socket.create_connection((host, port), timeout=5)
            self.sock.settimeout(30)
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        def close(self):
            if self.sock:
                self.sock.close()
                self.sock = None

        def write(self, data):
            write_frame(self.sock, data, 1)

        def read(self):
            return list(read_frame(self.sock, 2))

    interface = TcpInterface()
    return CMSISDAPProbe(DAPAccessCMSISDAP(interface.serial_number, interface=interface))
