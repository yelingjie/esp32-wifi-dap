import math
import struct
import time
from unittest.mock import Mock

import pytest

from host.capture import Capture
from host.server import FORMATS, create_app
from host.reverse import Link
from .test_reverse import FakeDevice


def channels(count, kind='f32'):
    return [dict(address=0x20000000 + 8*i, name=f'ch{i}', type=kind) for i in range(count)]


@pytest.mark.parametrize('kind', ['f32', 'f64'])
def test_ten_channels_100_frames(kind):
    capture = Capture(channels(10, kind), FORMATS)
    assert capture.plan[:2] == bytes([3, 10])
    size = capture.row.size
    rows = [capture.row.pack(10_000_000+i*1000, *[i+j for j in range(10)]) for i in range(100)]
    records = []
    limit = 1019 // size
    for offset in range(0, 100, limit):
        payload = struct.pack('<BI', 0, 2) + b''.join(rows[offset:offset+limit])
        assert len(payload) <= 1024
        records.extend(capture.decode(payload))
    assert len(records) == 100
    assert records[-1]['values'] == list(range(99, 109))
    assert records[-1]['missed'] == 2
    assert records[-1]['duration_ms'] == 1
    assert records[-1]['time'] - records[0]['time'] == pytest.approx(.099, abs=1e-6)


def test_mixed_types_and_invalid_samples():
    mixed = [dict(address=0x20000000+8*i, type=kind) for i, kind in enumerate(FORMATS)]
    c = Capture(mixed, FORMATS)
    packet = bytes(5)+c.row.pack(111, 1, -1, 2, -2, 3, -3, math.nan, 4.0)
    assert list(c.decode(packet))[0]['values'] == [1, -1, 2, -2, 3, -3, None, 4]
    for invalid in [packet, packet[:-1], bytes(3)]:
        with pytest.raises(ValueError):
            list(c.decode(invalid))
    with pytest.raises(RuntimeError):
        list(c.decode(bytes([3, 0, 0, 0, 0])))
    for invalid in [channels(11), [dict(type='f32',address=0x20000002)],
                    [dict(type='f64',address=0x3ffffffc)], [dict(type='f32',address=0x40000000)]]:
        with pytest.raises(ValueError):
            Capture(invalid, FORMATS)


def test_heartbeat_during_push():
    remote = FakeDevice('0123456789AB')
    link = Link(remote)
    remote.respond(b'\x04' + bytes(5))
    assert link.exchange(b'\x00') == b''
    assert list(link.batches) == [bytes(5)]


def test_capture_session_excludes_debugging(tmp_path):
    app = create_app(tmp_path)
    station = app.station
    backend = station.backend = Mock()
    station.connection_config = dict(backend='openocd')
    station.relay = Mock()
    link = station.relay.link
    link.closed.is_set.return_value = False
    link.exchange.side_effect = [b'', b'\x01', b'\x00', b'\x00']
    pkt = bytes(5) + struct.pack('<Qf', 9000, 1.5)
    link.drain_batches.side_effect = [[], [pkt]] + [[]] * 500
    try:
        with station.io:
            with pytest.raises(ValueError, match='新版'):
                station.start_capture(channels(1))
            station.start_capture(channels(1))
            station.scope = dict(id='capture', buffered=True)
            with pytest.raises(ValueError, match='独占'):
                station.require_target()
        deadline = time.monotonic() + 1
        while not station.events and time.monotonic() < deadline:
            time.sleep(.01)
        with station.io:
            assert station.events[-1]['values'] == [1.5]
            tail = bytes(5) + struct.pack('<Qf', 10000, 2.5)
            link.drain_batches.side_effect = [[tail]]
            station.stop_scope()
            assert station.events[-1]['values'] == [2.5]
            assert station.require_target() is backend
            backend.command.assert_called_with('poll on')
            link.exchange.assert_called_with(b'\x03\x00')
    finally:
        station.close()
