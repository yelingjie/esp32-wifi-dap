import io
import threading
from unittest.mock import Mock
import re
import struct
import time

import pytest

from host.server import create_app, memory_range
from .test_rtt import Memory
from .fixtures.flm import make_test_flm


@pytest.fixture
def app(tmp_path):
    app = create_app(tmp_path)
    app.config['TESTING'] = True
    yield app
    app.station.close()


@pytest.fixture
def client(app):
    client = app.test_client()
    token = re.search(r'name="dap-token" content="([^"]+)', client.get('/').text)[1]
    client.environ_base['HTTP_X_DAP_TOKEN'] = token
    return client


def test_blocks_cross_site_writes_and_untrusted_hosts(app):
    client = app.test_client()
    assert client.post('/api/disconnect').status_code == 403
    assert client.get('/api/status', headers={'Host':'attacker.example'}).status_code == 403


def test_upload_bin_and_reject_corrupt_flm(client, app):
    response = client.post('/api/upload', data={'file':(io.BytesIO(b'1234'), '../../firmware.bin')})
    assert response.status_code == 200
    assert response.json['name'] == 'firmware.bin'
    assert len(app.station.files()) == 1
    bad = client.post('/api/upload', data={'file':(io.BytesIO(b'not an ELF'), 'bad.flm')})
    assert bad.status_code == 400
    assert len(app.station.files()) == 1


def test_reject_invalid_memory_ranges():
    for address,length in [('0xffffffff','2'),('0','0'),('0','1048577'),('-1','4')]:
        with pytest.raises(ValueError):
            memory_range(address,length)


def test_load_valid_flm(client):
    response = client.post('/api/upload',data={'file':(io.BytesIO(make_test_flm()),'TEST_ONLY.FLM')})
    assert response.status_code == 200
    assert response.json['algorithm']['page_size'] == 256


def test_memory_download_is_actual_bytes(client, app):
    memory = Memory()
    memory.data[100:104] = b'test'
    app.station.backend = memory
    response = client.post('/api/memory', json={'address':'100','length':'4','download':True})
    assert response.status_code == 200
    assert response.data == b'test'
    assert 'attachment' in response.headers['Content-Disposition']


def test_scope_poll_decodes_types_and_reports_values(client, app):
    memory = Memory()
    struct.pack_into('<f', memory.data, 100, 1.25)
    struct.pack_into('<h', memory.data, 200, -123)
    app.station.backend = memory
    response = client.post('/api/scope', json={'channels':[
        {'name':'float','address':'100','type':'f32'},
        {'name':'signed','address':'200','type':'i16'}], 'interval_ms':'20'})
    assert response.status_code == 200
    deadline = time.monotonic() + 2
    while not any(e['kind']=='sample' for e in app.station.events) and time.monotonic()<deadline:
        time.sleep(.01)
    client.post('/api/scope', json={'stop':True})
    samples = [e for e in app.station.events if e['kind']=='sample']
    assert samples[0]['values'] == [1.25,-123]


def test_three_phase_ram_and_scope(client, app, monkeypatch):
    from unittest.mock import MagicMock
    from host.images import image_segments
    from host.server import ROOT

    backend = MagicMock()
    target = backend.target
    target.read32.return_value = 0x101f6413
    image = ROOT.parent / 'esp32/examples/stm32/three_phase/three_phase.axf'
    if not image.is_file():
        pytest.skip('需要 ESP32 仓库中的 examples/stm32 测试程序')
    segments = image_segments(image)
    target.read_memory_block8.side_effect = [data for _, data in segments]
    backend.read.return_value = struct.pack('<fff', 0, -0.866, 0.866)

    def attach(config):
        app.station.backend = backend

    monkeypatch.setattr(app.station, 'connect', attach)
    response = client.post('/api/three-phase', json=dict(host='localhost', port=4441, speed=100))
    assert response.status_code == 200
    target.resume.assert_called_once()
    config = client.get('/api/status').json['scope_config']
    assert [item['name'] for item in config['channels']] == ['phase_a', 'phase_b', 'phase_c']
    deadline = time.monotonic() + 2
    while not backend.read.called and time.monotonic() < deadline:
        time.sleep(.01)
    assert client.post('/api/control', json={'action': 'reset'}).status_code == 200
    assert app.station.scope is None
    backend.read.assert_called_with(config['channels'][0]['address'], 12)
    sample = next(event for event in app.station.events if event['kind'] == 'sample')
    assert sample['values'] == pytest.approx([0, -0.866, 0.866])


def test_programming_stops_acquisition_and_reports_failure(client, app):
    class FailingTarget(Memory):
        def program(self,*args):
            args[-1](0.8)
            raise RuntimeError('verify failed')
    app.station.backend = FailingTarget()
    uploaded = client.post('/api/upload',data={'file':(io.BytesIO(b'1234'),'firmware.bin')}).json
    app.station.scope = {'channels':[], 'interval_ms':1000}
    response = client.post('/api/flash',json={'firmware':uploaded['id'],'address':'0x08000000'})
    assert response.status_code == 200
    deadline=time.monotonic()+2
    while app.station.busy and time.monotonic()<deadline:
        time.sleep(.01)
    assert app.station.scope is None
    last = client.get('/api/status').json['last_flash']
    assert last['state'] == 'failed' and last['progress'] == 0.8 and last['stage'] == '校验固件'
    assert any(e['kind']=='flash' and e['state']=='failed' for e in app.station.events)
    assert not any(e['kind']=='flash' and e['state']=='complete' for e in app.station.events)

def test_axf_symbols_offline(client):
    uploaded = client.post('/api/upload', data={'file': (io.BytesIO(make_test_flm()), 'fixture.axf')})
    assert uploaded.status_code == 200
    response = client.get('/api/axf/' + uploaded.json['id'])
    assert response.status_code == 200
    symbols = {s['name']: s for s in response.json['symbols']}
    assert symbols['FlashDevice']['address'] == 0x1000
    assert symbols['FlashDevice']['format'] is None
    assert symbols['Init']['kind'] == '函数'
    assert symbols['Init']['address'] == 0


def prepare_switch(app, client):
    station = app.station
    station.backend = Mock()
    station.relay = Mock(link=None, owner=threading.Lock(), local_port=45678)
    station.connection_config = dict(backend='pyocd', uid='CCDBA792175C', speed='100', nreset=False)
    station.session_id = 'session'
    file = client.post('/api/upload', data={'file': (io.BytesIO(b'1234'), 'demo.bin')}).json
    return dict(session_id='session', firmware=file['id'],
                engine=dict(backend='openocd', target='stm32f4x.cfg'))


def wait_flash(station):
    deadline = time.monotonic() + 3
    while station.busy and time.monotonic() < deadline:
        time.sleep(.01)
    assert not station.busy
    return [e for e in station.events if e['kind'] == 'flash'][-1]


def test_switch_cfg_then_flm(client, app, monkeypatch):
    job = prepare_switch(app, client)
    station = app.station
    old = station.backend
    cfg, flm = Mock(), Mock()
    for name, factory in [('OpenOcdBackend', cfg), ('FlmBackend', flm)]:
        factory.return_value.program.return_value = 4
        monkeypatch.setattr('host.server.' + name, factory)
    for _ in range(2):
        assert client.post('/api/flash', json=job).status_code == 200
        assert wait_flash(station)['state'] == 'complete'
    old.close.assert_called_once()
    cfg.assert_called_once()
    assert cfg.call_args.args[1:4] == (45678, 'target/stm32f4x.cfg', 100)
    assert cfg.return_value.program.call_count == 2
    file = client.post('/api/upload', data={'file': (io.BytesIO(make_test_flm()), 'demo.flm')}).json
    job['engine'] = dict(backend='flm', algorithm=file['id'], ram_start='0x20000000', ram_size='0x5000')
    assert client.post('/api/flash', json=job).status_code == 200
    assert wait_flash(station)['state'] == 'complete'
    assert flm.call_args.args[3:6] == (100, 0x20000000, 0x5000)
    cfg.return_value.close.assert_called_once()
    assert station.session_id == 'session' and station.connection_config['uid'] == 'CCDBA792175C'


@pytest.mark.parametrize('recover', [True, False])
def test_switch_failure(client, app, monkeypatch, recover):
    job = prepare_switch(app, client)
    prev = Mock(side_effect=None if recover else RuntimeError('lost'))
    monkeypatch.setattr('host.server.PyOcdBackend', prev)
    monkeypatch.setattr('host.server.OpenOcdBackend', Mock(side_effect=RuntimeError('bad cfg')))
    assert client.post('/api/flash', json=job).status_code == 200
    assert wait_flash(app.station)['state'] == 'failed'
    prev.return_value.program.assert_not_called()
    if recover:
        assert app.station.backend is prev.return_value
        assert app.station.connection_config['backend'] == 'pyocd'
    else:
        assert app.station.backend is app.station.relay is app.station.session_id is None


def test_invalid_switch_keeps_connection(client, app):
    job = prepare_switch(app, client)
    for engine in [dict(backend='flm'), dict(backend='openocd', target='generic_cortex_m.cfg'),
                   dict(backend='openocd', uid='000000000001')]:
        assert client.post('/api/flash', json=dict(job, engine=engine)).status_code == 400
    assert client.post('/api/flash', json=dict(job, session_id='old')).status_code == 400
    app.station.backend.close.assert_not_called()
    app.station.backend.program.assert_not_called()
