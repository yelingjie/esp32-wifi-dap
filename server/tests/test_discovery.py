from ipaddress import IPv4Network
import socket
from unittest.mock import MagicMock

from host import discovery


def test_discovery_filters_replies_and_deduplicates(monkeypatch):
    nonce = b'12345678'
    network = IPv4Network('192.168.1.0/24')
    monkeypatch.setattr(discovery, 'local_networks', lambda: {network})
    monkeypatch.setattr(discovery.secrets, 'token_bytes', lambda size: nonce)
    transport = MagicMock()
    monkeypatch.setattr(socket, 'socket', lambda *args: transport)
    sock = transport.__enter__.return_value
    reply = b'DAPINFO1' + nonce + bytes.fromhex('CCDBA792175C') + (4441).to_bytes(2, 'big')
    peer = ('192.168.1.5', 4442)
    second = reply[:21] + bytes.fromhex('5D') + reply[22:]
    sock.recvfrom.side_effect = [
        (reply[:-1], peer), (reply, ('192.168.2.1', 4442)),
        (reply.replace(nonce, b'87654321'), ('192.168.1.7', 4442)),
        (reply, peer), socket.timeout(), (reply, peer),
        (second, ('192.168.1.6', 4442)), socket.timeout(),
    ]
    assert discovery.discover() == [
        dict(host='192.168.1.5', port=4441, serial='CCDBA792175C'),
        dict(host='192.168.1.6', port=4441, serial='CCDBA792175D'),
    ]
    sock.sendto.assert_called_with(b'DAPFIND1' + nonce, ('192.168.1.255', 4442))
