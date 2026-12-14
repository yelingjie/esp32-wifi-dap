"""Unpaired reverse CMSIS-DAP sessions for trusted networks."""
from collections import deque
import hashlib
import select
import socket
import socketserver
import threading
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .transport import recv_exact


class Link:
    def __init__(self, sock):
        self.sock = sock
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.batches = deque()
        self.tx = 0
        self.rx = 0
        private = X25519PrivateKey.generate()
        hello = b'DAPLINK2' + private.public_key().public_bytes_raw()
        sock.sendall(hello)
        client = recv_exact(sock, 32)
        shared = private.exchange(X25519PublicKey.from_public_bytes(client))
        self.cipher = AESGCM(hashlib.sha256(hello + client + shared).digest())
        uid = self.receive()
        if len(uid) != 6:
            raise ValueError('Invalid UID')
        self.uid = uid.hex().upper()

    def send(self, data):
        header = len(data).to_bytes(2, 'big')
        nonce = b'SERV' + self.tx.to_bytes(8, 'big')
        self.tx += 1
        self.sock.sendall(header + self.cipher.encrypt(nonce, data, header))

    def receive(self):
        header = recv_exact(self.sock, 2)
        size = int.from_bytes(header, 'big')
        if not 1 <= size <= 1025:
            raise ValueError('Invalid record length')
        nonce = b'NODE' + self.rx.to_bytes(8, 'big')
        self.rx += 1
        return self.cipher.decrypt(nonce, recv_exact(self.sock, size + 16), header)

    def exchange(self, data):
        with self.lock:
            if self.closed.is_set():
                raise ConnectionError('设备已离线')
            try:
                self.send(data)
                response = self.receive()
                while response[0] == 4:
                    self._queue_batch(response)
                    response = self.receive()
                if response[:1] != data[:1]:
                    raise ValueError('Invalid response')
                return response[1:]
            except (InvalidTag, ValueError, OSError) as error:
                self.close()
                raise ConnectionError('设备反向连接已中断') from error

    def _queue_batch(self, packet):
        if packet[:1] != b'\x04' or len(self.batches) >= 256:
            raise ValueError('Unexpected or excessive scope data')
        self.batches.append(packet[1:])

    def drain_batches(self):
        # Same lock as exchange: only one reader advances the AES-GCM counter.
        with self.lock:
            try:
                while len(self.batches) < 32 and select.select([self.sock], [], [], 0)[0]:
                    self._queue_batch(self.receive())
                packets = list(self.batches)
                self.batches.clear()
                return packets
            except (InvalidTag, ValueError, OSError) as error:
                self.close()
                raise ConnectionError('探针采样连接已中断') from error

    def close(self):
        self.closed.set()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class DeviceHub:
    def __init__(self):
        self.links = {}
        self.lock = threading.Lock()
        self.port = None

    def devices(self):
        with self.lock:
            return sorted(uid for uid, link in self.links.items() if not link.closed.is_set())

    def get(self, uid):
        with self.lock:
            link = self.links.get(uid)
            if not link or link.closed.is_set():
                raise ValueError('设备已离线，请重新选择')
            return link

    def register(self, link):
        with self.lock:
            old = self.links.get(link.uid)
            if old:
                old.close()
            self.links[link.uid] = link

    def unregister(self, link):
        link.close()
        with self.lock:
            if self.links.get(link.uid) is link:
                del self.links[link.uid]

    def start(self, port):
        hub = self
        self.port = port

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(8)
                self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                link = None
                try:
                    link = Link(self.request)
                    link.send(b'OK')
                    hub.register(link)
                    while not link.closed.wait(4):
                        link.exchange(b'\x00')
                except (InvalidTag, ValueError, OSError):
                    pass
                finally:
                    if link:
                        hub.unregister(link)

        class Discovery(socketserver.BaseRequestHandler):
            def handle(self):
                data, sock = self.request
                if len(data) == 16 and data.startswith(b'DAPSRCH1'):
                    reply = b'DAPADDR1' + data[8:] + port.to_bytes(2, 'big')
                    sock.sendto(reply, self.client_address)

        self.tcp = socketserver.ThreadingTCPServer(('0.0.0.0', port), Handler)
        self.tcp.daemon_threads = True
        threading.Thread(target=self.tcp.serve_forever, daemon=True).start()
        try:
            self.udp = socketserver.UDPServer(('0.0.0.0', 4443), Discovery)
        except OSError:
            print('UDP 4443 不可用，请在手机上手动填写服务器地址')
        else:
            threading.Thread(target=self.udp.serve_forever, daemon=True).start()
