import hashlib
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from host.reverse import DeviceHub, Link
from host.server import create_app


class FakeDevice:
    def __init__(self, uid):
        self.uid = uid
        self.pending = bytearray()
        self.tx = 0
        self.rx = 0
        self.shutdown = Mock()
        self.close = Mock()

    def recv(self, size):
        data = self.pending[:min(size, 5)]
        del self.pending[:len(data)]
        return bytes(data)

    def respond(self, payload):
        header = len(payload).to_bytes(2, 'big')
        nonce = b'NODE' + self.tx.to_bytes(8, 'big')
        self.pending.extend(header + self.cipher.encrypt(nonce, payload, header))
        self.tx += 1

    def sendall(self, data):
        if data.startswith(b'DAPLINK2'):
            private = X25519PrivateKey.generate()
            public = private.public_key().public_bytes_raw()
            self.pending.extend(public)
            shared = private.exchange(X25519PublicKey.from_public_bytes(data[8:]))
            self.cipher = AESGCM(hashlib.sha256(data + public + shared).digest())
            self.respond(bytes.fromhex(self.uid))
            return
        nonce = b'SERV' + self.rx.to_bytes(8, 'big')
        self.rx += 1
        payload = self.cipher.decrypt(nonce, data[2:], data[:2])
        if payload == b'OK':
            return
        if payload == b'\x01\x00\x03':
            self.respond(b'\x01\x00\x0c' + self.uid.encode())
        else:
            self.respond(payload)


def test_device_registration_and_reconnect():
    uid = 'CCDBA792175C'
    with pytest.raises(ValueError, match='Invalid UID'):
        Link(FakeDevice('0001'))
    hub = DeviceHub()
    old = Link(FakeDevice(uid))
    hub.register(old)
    link = Link(FakeDevice(uid))
    link.send(b'OK')
    hub.register(link)
    assert old.closed.is_set()
    hub.unregister(old)
    assert hub.devices() == [uid]
    assert hub.get(uid).exchange(b'\x01\x00\x03') == b'\x00\x0c' + uid.encode()
    assert link.exchange(b'\x02') == b''
    assert link.exchange(b'\x00') == b''
    assert hub.devices() == [uid]
    hub.unregister(link)
    assert not hub.devices()


def test_web_device_selection(tmp_path):
    app = create_app(tmp_path)
    try:
        hub = app.station.hub
        for uid in ['CCDBA792175C', 'CCDBA792175D']:
            hub.register(Link(FakeDevice(uid)))
        client = app.test_client()
        status = client.get('/api/status').json
        assert status['devices'] == ['CCDBA792175C', 'CCDBA792175D']
        assert not status['connected']
        assert '/api/pairing' not in {rule.rule for rule in app.url_map.iter_rules()}
        assert 'pairing' not in status
        with pytest.raises(ValueError, match='离线'):
            app.station.connect({'uid': '000000000001'})
    finally:
        app.station.close()
