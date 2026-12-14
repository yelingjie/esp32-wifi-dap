"""Run a real MCP stdio client against an isolated station with simulated hardware."""
import asyncio
import os
from pathlib import Path
import sys
import threading
from unittest.mock import Mock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from werkzeug.serving import make_server

from host.server import ROOT, create_app
from .fixtures.flm import make_test_flm
from .test_rtt import target_rtt


def test_stdio_workflow(tmp_path, monkeypatch):
    app = create_app(tmp_path / 'uploads')
    station = app.station
    uid = 'CCDBA792175C'
    session = 'a'*32
    memory = target_rtt()
    memory.program = Mock(return_value=4)
    memory.control = Mock()
    monkeypatch.setattr(station.hub, 'devices', lambda: [uid])
    monkeypatch.setattr('host.server.find_openocd', lambda: ROOT / 'bin/openocd.exe')
    monkeypatch.setattr(station, '_switch_engine', Mock())
    (tmp_path/'demo.bin').write_bytes(b'test')
    (tmp_path/'demo.axf').write_bytes(make_test_flm())
    (tmp_path/'demo.flm').write_bytes(make_test_flm())
    monkeypatch.setattr('host.server.flm_metadata', lambda path: dict(name='fixture'))

    def attach(config):
        station.backend = memory
        station.connection_config = config
        station.session_id = session
        return {'serial': uid}
    monkeypatch.setattr(station, 'connect', attach)
    web = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=web.serve_forever, daemon=True)
    thread.start()
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT/'dap_mcp.py')],
                                   env={**os.environ, 'DAP_SERVER_PORT':str(web.server_port),
                                        'DAP_MCP_FILES':str(tmp_path),'PYTHONUTF8':'1'})

    async def exercise():
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            assert len(tools) >= 19
            async def call(tool, fail=False, **kwargs):
                result = await client.call_tool(tool, kwargs)
                assert result.isError == fail, (tool, result.content)
                return result.structuredContent

            assert (await call('dap_status'))['devices'] == [uid]
            await call('upload_artifact', relative_path='../demo.bin', fail=True)
            await call('upload_artifact', relative_path='untrusted.cfg', fail=True)
            image = await call('upload_artifact', relative_path='demo.bin')
            symbols = await call('upload_artifact', relative_path='demo.axf')
            algo = await call('upload_artifact', relative_path='demo.flm')
            assert (await call('find_symbols', file_id=symbols['id'], query='Init'))['total'] >= 1
            assert len((await call('list_artifacts', query='demo'))['files']) == 3
            assert (await call('connect_target', uid=uid))['session_id'] == session
            await call('connect_target', uid=uid, fail=True)
            await call('control_target', session_id='b'*32, action='reset', fail=True)
            memory.control.assert_not_called()
            await call('control_target', session_id=session, action='resume')
            memory.control.assert_called_once_with('resume')
            data = await call('read_memory', session_id=session, address='0x64', length=6)
            assert bytes.fromhex(data['hex']) == b'SEGGER'
            rtt = await call('start_rtt', session_id=session, address='0', search_bytes=1024)
            assert rtt['address'] == '0x64'
            assert (await call('send_rtt', session_id=session, text='ok'))['written'] == 3
            scope = await call('start_scope', session_id=session, channels=[
                dict(name='value', type='u32', address='0x200')])
            await asyncio.sleep(.15)
            samples = await call('read_events', kind='sample', session_id=session,
                                 scope_id=scope['scope_id'], after=scope['after'])
            assert samples['events'][0]['values'] == [0x44434241]
            assert (await call('read_events', kind='rtt', session_id=session))['events'][0]['text'] == 'GHAB'
            await call('stop_scope', session_id=session, scope_id='f'*32, fail=True)
            await call('stop_scope', session_id=session, scope_id=scope['scope_id'])
            await call('stop_rtt', session_id=session)
            job = dict(session_id=session, firmware_id=image['id'], algorithm_id=algo['id'],
                       ram_start='0x20000000', ram_size='0x5000')
            await call('prepare_flash', fail=True, **job)
            plan = await call('prepare_flash', bin_address='0x08000000', **job)
            await call('execute_flash', plan_id=plan['plan_id'], confirm_erase=False, fail=True)
            staged = station.storage / (image['id'] + '.bin')
            staged.write_bytes(b'changed')
            await call('execute_flash', plan_id=plan['plan_id'], confirm_erase=True, fail=True)
            staged.write_bytes(b'test')
            plan = await call('prepare_flash', bin_address='0x08000000', **job)
            memory.program.assert_not_called()
            submitted = await call('execute_flash', plan_id=plan['plan_id'], confirm_erase=True)
            await call('execute_flash', plan_id=plan['plan_id'], confirm_erase=True, fail=True)
            await asyncio.sleep(.05)
            assert (await call('flash_status', job_id=submitted['job_id']))['state'] == 'complete'
            memory.program.assert_called_once()
            await call('disconnect_target', session_id=session)
            assert not (await call('dap_status'))['connected']
    try:
        asyncio.run(exercise())
    finally:
        web.shutdown()
        web.server_close()
        thread.join(timeout=2)
        station.close()


def test_exports_and_flash_example(tmp_path, monkeypatch):
    import httpx
    import dap_mcp as bridge

    app = create_app(tmp_path/'uploads')
    station = app.station
    station.backend = target_rtt()
    station.session_id = '1'*32
    station.connection_config = {'uid': 'CCDBA792175C', 'backend': 'pyocd'}
    scope_id = '2'*32
    monkeypatch.setattr(bridge, 'EXPORTS', tmp_path/'exports')
    monkeypatch.setattr(bridge, 'FILES', ROOT.parent/'esp32/examples/stm32/three_phase')
    monkeypatch.setattr('host.server.find_openocd', lambda: ROOT/'bin/openocd.exe')
    try:
        with httpx.Client(transport=httpx.WSGITransport(app=app), base_url='http://127.0.0.1') as api:
            monkeypatch.setattr(bridge, 'api', api)
            dumped = bridge.read_memory(station.session_id, '100', 6, True)
            assert Path(dumped['path']).read_bytes() == b'SEGGER'
            for value in [0.5, 0.75]:
                station.emit('sample', scope_id=scope_id, values=[value])
            export = bridge.export_scope_csv(station.session_id, scope_id)
            assert export['count'] == 2
            assert '0.75' in Path(export['path']).read_text(encoding='utf-8-sig')
            if (bridge.FILES/'f405_rtt.hex').exists():
                axf = bridge.upload_artifact('f405_rtt.axf')
                symbols = bridge.find_symbols(axf['id'], 'phase_')['symbols']
                assert {s['name'] for s in symbols if s['format'] == 'f32'} == {'phase_a','phase_b','phase_c'}
                fw = bridge.upload_artifact('f405_rtt.hex')
                snapshot = bridge.state
                def status_with_cfg():
                    return dict(snapshot(), targets=['stm32f4x.cfg'])
                monkeypatch.setattr(bridge, 'state', status_with_cfg)
                preview = bridge.prepare_flash(station.session_id, fw['id'], target_cfg='stm32f4x.cfg')
                assert preview['regions'][0]['address'] == '0x8000000'
                assert preview['sha256'] == fw['sha256']
    finally:
        bridge.plans.clear()
        station.close()
