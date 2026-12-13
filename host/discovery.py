"""Discover WiFi DAP probes on local IPv4 broadcast networks."""
from ipaddress import IPv4Address, IPv4Interface
import secrets
import socket
import time

import psutil


PORT = 4442


def local_networks():
    stats = psutil.net_if_stats()
    networks = set()
    for name, addresses in psutil.net_if_addrs().items():
        if name not in stats or not stats[name].isup:
            continue
        for address in addresses:
            if address.family != socket.AF_INET or not address.netmask or address.ptp:
                continue
            interface = IPv4Interface(f'{address.address}/{address.netmask}')
            if not interface.ip.is_loopback and 0 < interface.network.prefixlen <= 30:
                networks.add(interface.network)
    return networks


def parse_reply(data, peer, nonce, networks):
    host, port = peer
    if port != PORT or len(data) != 24 or data[:16] != b'DAPINFO1' + nonce:
        return None
    if not any(IPv4Address(host) in network for network in networks):
        return None
    tcp_port = int.from_bytes(data[22:], 'big')
    if not tcp_port:
        return None
    return dict(host=host, port=tcp_port, serial=data[16:22].hex().upper())


def discover():
    networks = local_networks()
    nonce = secrets.token_bytes(8)
    probes = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
        sock.bind(('0.0.0.0', 0))
        for _ in range(2):
            sent = False
            for network in networks:
                try:
                    sock.sendto(b'DAPFIND1' + nonce, (str(network.broadcast_address), PORT))
                    sent = True
                except OSError:
                    continue
            if not sent:
                raise OSError('无法发出局域网广播，请检查服务器网卡和 UDP 4442 权限')
            deadline = time.monotonic() + 0.9
            while (remaining := deadline - time.monotonic()) > 0:
                sock.settimeout(remaining)
                try:
                    data, peer = sock.recvfrom(2048)
                except socket.timeout:
                    break
                except ConnectionResetError:
                    continue
                probe = parse_reply(data, peer, nonce, networks)
                if probe:
                    probes[(probe['serial'], probe['host'])] = probe
    return [probes[key] for key in sorted(probes)]
