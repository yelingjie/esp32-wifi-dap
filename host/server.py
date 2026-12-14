"""Local HTTP application. Start with python -m host.server."""
import atexit
from collections import deque
import codecs
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import struct
import threading
import time
import uuid

from flask import Flask, Response, g, jsonify, render_template, request, send_file

from .backends import FlmBackend, OpenOcdBackend, PyOcdBackend, find_openocd, flm_metadata
from .rtt import Rtt
from .transport import Relay, probe_info
from .reverse import DeviceHub
from .capture import Capture

ROOT = Path(__file__).resolve().parents[1]
FORMATS = {'u8': 'B', 'i8': 'b', 'u16': 'H', 'i16': 'h', 'u32': 'I', 'i32': 'i', 'f32': 'f', 'f64': 'd'}


def number(value, maximum=0xffffffff, minimum=0):
    if isinstance(value, bool):
        raise ValueError('数值格式错误')
    result = int(str(value), 0)
    if not minimum <= result <= maximum:
        raise ValueError(f'数值必须在 {minimum} 到 {maximum} 之间')
    return result


def memory_range(address, length):
    start = number(address)
    count = number(length, 1024 * 1024, 1)
    if start + count > 0x100000000:
        raise ValueError('内存地址范围溢出')
    return start, count


class Workstation:
    def __init__(self, storage):
        self.storage = Path(storage)
        self.storage.mkdir(parents=True, exist_ok=True)
        self.io = threading.RLock()
        self.hub = DeviceHub()
        self.events_lock = threading.Lock()
        self.events = deque(maxlen=4000)
        self.sequence = 0
        self.backend = None
        self.relay = None
        self.busy = False
        self.last_flash = None
        self.flash_job_id = None
        self.scope = None
        self.capture = None
        self.rtt = None
        self.info = None
        self.connection_config = None
        self.session_id = None
        self.closed = threading.Event()
        self.worker = threading.Thread(target=self.poll, daemon=True)
        self.worker.start()

    def emit(self, kind, **data):
        with self.events_lock:
            self.sequence += 1
            data.setdefault('time', time.time())
            if kind == 'flash':
                data['job_id'] = self.flash_job_id
            if kind in ('flash', 'rtt', 'sample', 'acquisition_error'):
                data['session_id'] = self.session_id
            event = dict(id=self.sequence, kind=kind, **data)
            self.events.append(event)
            if kind == 'flash':
                self.last_flash = event

    def log(self, text):
        self.emit('log', text=str(text))

    def files(self):
        result = []
        for path in sorted(self.storage.glob('*.json')):
            try:
                result.append(json.loads(path.read_text(encoding='utf-8')))
            except (OSError, ValueError):
                continue
        return result

    def file(self, file_id, suffixes):
        if not re.fullmatch(r'[a-f0-9]{32}', str(file_id)):
            raise ValueError('文件标识无效')
        meta_path = self.storage / (file_id + '.json')
        if not meta_path.exists():
            raise ValueError('文件不存在，请重新加载')
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        if meta['suffix'] not in suffixes:
            raise ValueError('文件格式不匹配')
        return self.storage / (file_id + meta['suffix'])

    def start_capture(self, channels):
        if self.rtt or self.scope:
            raise ValueError('请先停止 RTT 和当前示波器采集，探针采样独占 SWD')
        link = self.relay.link if self.relay else None
        capture = Capture(channels, FORMATS)
        if not link or link.exchange(b'\x00') != b'\x01':
            raise ValueError('需要支持缓存采样的新版 ESP32 固件和反向连接')
        openocd = self.connection_config.get('backend') == 'openocd'
        if openocd:
            self.backend.command('poll off')
        try:
            # Prime the AHB-AP and select its register bank before handing off SWD.
            self.backend.read(channels[0]['address'] & ~3, 4)
            link.drain_batches()
            if link.exchange(capture.plan) != b'\x00':
                raise RuntimeError('探针无法启动采样，请检查 RAM 地址、SWD 和可用缓存')
            self.capture = capture
            capture.last_packet = time.monotonic()
        except Exception:
            if openocd:
                self.backend.command('poll on')
            raise

    def _consume_samples(self, capture, scope_id):
        for packet in self.relay.link.drain_batches():
            for sample in capture.decode(packet):
                self.emit('sample', scope_id=scope_id, **sample)

    def stop_scope(self):
        previous = self.scope
        self.scope = None
        if self.capture is None:
            return
        capture, self.capture = self.capture, None
        link = self.relay.link
        if link.closed.is_set():
            return
        try:
            if link.exchange(b'\x03\x00') != b'\x00':
                self.log('探针报告 SWD 采样故障，请检查目标连接')
            else:
                self._consume_samples(capture, previous['id'])
        finally:
            if self.connection_config.get('backend') == 'openocd' and not link.closed.is_set():
                self.backend.command('poll on')

    def require_target(self):
        if self.capture:
            raise ValueError('探针正在独占 SWD，请先停止高速采样')
        if not self.backend:
            raise ValueError('请先连接目标')
        if self.busy:
            raise ValueError('正在烧录，请稍候')
        return self.backend

    def disconnect(self):
        with self.io:
            if self.busy:
                raise ValueError('烧录期间不能断开连接')
            try:
                self.stop_scope()
            except Exception as error:
                self.log(f'结束采样时连接异常：{error}')
            self.rtt = None
            try:
                if self.backend:
                    self.backend.close()
            finally:
                self.backend = None
                if self.relay:
                    self.relay.close()
                    self.relay = None
                self.info = None
                self.connection_config = None
                self.session_id = None

    def connect(self, config):
        uid = config.get('uid')
        if 'uid' in config and (not isinstance(uid, str) or not re.fullmatch('[0-9A-F]{12}', uid)):
            raise ValueError('请先选择在线设备 UID')
        host = str(uid or config.get('host', '')).strip()
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.\-]{0,252}', host):
            raise ValueError('请填写探针 IPv4 地址或主机名')
        port = number(config.get('port', '4441'), 65535, 1)
        with self.io:
            link = self.hub.get(uid) if uid else None
            if link and self.backend:
                raise ValueError('请先断开当前目标')
            self.disconnect()
            relay = Relay(host, port, link) if link else Relay(host, port)
            try:
                info = probe_info('127.0.0.1', relay.local_port)
                if link and info['serial'].upper() != uid:
                    raise ValueError('设备 UID 与调试接口序列号不一致')
                backend = self._open_engine(relay, self._engine_spec(config))
                self.backend, self.relay, self.info = backend, relay, info
                self.connection_config = dict(config)
                self.session_id = uuid.uuid4().hex
                self.log(f'目标已连接，设备 {host}，本地转发 127.0.0.1:{relay.local_port}')
                return info
            except Exception:
                relay.close()
                raise

    def _engine_spec(self, config):
        speed = number(config.get('speed', '500'), 5000, 10)
        reset = bool(config.get('nreset'))
        mode = config.get('backend')
        if mode == 'pyocd':
            return PyOcdBackend, (speed, 'cortex_m', reset)
        if mode == 'flm':
            path = self.file(config.get('algorithm'), {'.flm'})
            start, size = memory_range(config.get('ram_start'), config.get('ram_size'))
            return FlmBackend, (path, speed, start, size, self.log, reset)
        if mode != 'openocd':
            raise ValueError('请选择 OpenOCD 或 FLM 引擎')
        if config.get('algorithm'):
            path = self.file(config['algorithm'], {'.cfg'})
        else:
            choice = str(config.get('target', ''))
            if not re.fullmatch(r'[a-zA-Z0-9_\-]+\.cfg', choice):
                raise ValueError('请选择目标配置或加载 CFG 文件')
            path = (ROOT / 'host' / 'configs' / choice if choice == 'generic_cortex_m.cfg'
                    else 'target/' + choice)
        return OpenOcdBackend, (path, speed, self.storage, self.log, reset)

    @staticmethod
    def _open_engine(relay, spec):
        if not relay.owner.acquire(timeout=5):
            raise TimeoutError('探针转发连接未释放')
        relay.owner.release()
        engine, args = spec
        return engine('127.0.0.1', relay.local_port, *args)

    def _switch_engine(self, settings, spec):
        previous = self._engine_spec(self.connection_config)
        if previous == spec:
            return
        self.log('正在切换烧录引擎 ' + settings['backend'])
        try:
            self.backend.close()
            self.backend = self._open_engine(self.relay, spec)
        except Exception as error:
            try:
                self.backend = self._open_engine(self.relay, previous)
            except Exception as recovery:
                relay = self.relay
                self.backend = self.relay = self.info = None
                self.connection_config = self.session_id = None
                relay.close()
                raise RuntimeError(f'切换失败：{error}，恢复失败：{recovery}，请重新连接目标') from error
            raise RuntimeError(f'切换失败，已恢复原调试引擎：{error}') from error
        self.connection_config = settings

    def flash(self, config):
        with self.io:
            self.require_target()
            if config.get('session_id') != self.session_id:
                raise ValueError('目标连接已变更，请刷新页面后重新检查算法和固件')
            path = self.file(config.get('firmware'), {'.bin', '.hex', '.elf', '.axf'})
            address = number(config.get('address', '0x08000000')) if path.suffix == '.bin' else None
            settings = dict(self.connection_config or {})
            options = config.get('engine')
            if options is not None:
                allowed = {'backend', 'target', 'algorithm', 'ram_start', 'ram_size'}
                if not isinstance(options, dict) or not set(options) <= allowed or 'backend' not in options:
                    raise ValueError('无效的烧录算法参数')
                for key in allowed:
                    settings.pop(key, None)
                settings.update(options)
            if settings.get('backend') == 'pyocd':
                raise ValueError('请选择 CFG 或 FLM 烧录算法')
            if (settings.get('backend') == 'openocd' and not settings.get('algorithm')
                    and settings.get('target') == 'generic_cortex_m.cfg'):
                raise ValueError('通用配置不能烧录，请选择芯片 CFG')
            spec = self._engine_spec(settings) if settings else None
            self.busy = True
            self.flash_job_id = job_id = uuid.uuid4().hex
            self.last_flash = None
            # Flash algorithms overwrite RAM and reset the target: stop acquisition.
            self.scope = None
            self.rtt = None
        def run():
            with self.io:
                try:
                    fraction = 0
                    stage = '准备烧录引擎'
                    self.emit('flash', state='running', progress=0, stage=stage)

                    def progress(value):
                        nonlocal fraction, stage
                        value = min(0.98, round(value, 3))
                        if value <= fraction:
                            return
                        fraction = value
                        if value >= 0.98:
                            stage = '复位运行' if config.get('reset', True) else '完成校验'
                        elif value >= 0.8:
                            stage = '校验固件'
                        elif value >= 0.15:
                            stage = '擦除并写入 Flash'
                        elif value >= 0.08:
                            stage = '复位并暂停目标'
                        self.emit('flash', state='running', progress=fraction, stage=stage)

                    if spec:
                        self._switch_engine(settings, spec)
                    progress(0.05)
                    count = self.backend.program(path, address, bool(config.get('reset', True)), progress)
                    self.log(f'烧录及校验成功，共 {count} 字节')
                    self.emit('flash', state='complete', progress=1, size=count)
                except Exception as error:
                    self.log('烧录失败: ' + str(error))
                    self.emit('flash', state='failed', error=str(error), progress=fraction, stage=stage)
                finally:
                    self.busy = False
        threading.Thread(target=run, daemon=True).start()
        return job_id

    def poll(self):
        next_scope = 0
        next_rtt = 0
        while not self.closed.wait(0.01):
            if self.busy or not self.io.acquire(blocking=False):
                continue
            try:
                now = time.monotonic()
                if self.relay and self.relay.link and self.relay.link.closed.is_set():
                    self.disconnect()
                    self.log('设备离线，目标会话已结束')
                    continue
                if self.capture:
                    self._consume_samples(self.capture, self.scope['id'])
                    if now - self.capture.last_packet > 2:
                        raise TimeoutError('超过 2 秒未收到探针采样包')
                elif self.backend and self.scope and now >= next_scope:
                    config = self.scope
                    begin = time.monotonic()
                    values = []
                    for address, fmt in config['reads']:
                        data = self.backend.read(address, struct.calcsize(fmt))
                        values.extend(value if math.isfinite(value) else None
                                      for value in struct.unpack(fmt, data))
                    elapsed_ms = (time.monotonic() - begin) * 1000
                    self.emit('sample', scope_id=config['id'], values=values,
                              duration_ms=round(elapsed_ms, 2))
                    next_scope = time.monotonic() + max(0, config['interval_ms'] / 1000 - elapsed_ms / 1000)
                if self.rtt and now >= next_rtt:
                    data = self.rtt.read()
                    if data:
                        self.emit('rtt', text=self.rtt_decoder.decode(data))
                    next_rtt = time.monotonic() + 0.05
            except Exception as error:
                try:
                    self.stop_scope()
                except Exception as stop_error:
                    self.log(str(stop_error))
                self.rtt = None
                self.log('采集已停止: ' + str(error))
                self.emit('acquisition_error', error=str(error))
            finally:
                self.io.release()

    def close(self):
        self.closed.set()
        if not self.busy:
            self.disconnect()


def create_app(storage=None):
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024
    station = Workstation(storage or ROOT / 'runtime' / 'uploads')
    app.station = station
    token = secrets.token_urlsafe(32)
    atexit.register(station.close)

    @app.before_request
    def local_access():
        if request.host.split(':')[0] not in ('localhost', '127.0.0.1'):
            return jsonify(error='仅允许本机访问'), 403
        if request.method != 'GET' and request.headers.get('X-DAP-Token') != token:
            return jsonify(error='页面已过期，请刷新'), 403

        # Keep MCP session validation and the operation under the same RLock.
        expected = request.headers.get('X-DAP-Session')
        if expected is not None:
            if station.busy or not station.io.acquire(timeout=2):
                return jsonify(error='目标正忙，请先查询状态'), 409
            g.dap_locked = True
            if station.busy or not station.session_id or expected != station.session_id:
                return jsonify(error='调试会话已变更，请重新查询目标'), 409

    @app.teardown_request
    def release_station(error):
        if g.pop('dap_locked', False):
            station.io.release()

    @app.errorhandler(Exception)
    def error_response(error):
        from werkzeug.exceptions import HTTPException
        code = error.code if isinstance(error, HTTPException) else 400
        if not isinstance(error, (ValueError, OSError, RuntimeError, HTTPException)):
            logging.exception('Request failed')
        return jsonify(error=str(error)), code

    @app.get('/')
    def index():
        return render_template('index.html', token=token)

    @app.get('/api/status')
    def status():
        executable = find_openocd()
        targets = ['generic_cortex_m.cfg']
        if executable:
            scripts = executable.parent.parent / 'share' / 'openocd' / 'scripts' / 'target'
            targets.extend(sorted(p.name for p in scripts.glob('*.cfg')))
        return jsonify(mcp_api=1, event_cursor=station.sequence, devices=station.hub.devices(),
                       device_port=station.hub.port,
                       connected=station.backend is not None, busy=station.busy, info=station.info,
                       flash_job_id=station.flash_job_id, last_flash=station.last_flash,
                       connection_config=station.connection_config, session_id=station.session_id,
                       scope=bool(station.scope), scope_config=station.scope, rtt=bool(station.rtt),
                       relay_port=station.relay.local_port if station.relay else None,
                       openocd=str(executable) if executable else None, targets=targets, files=station.files())

    @app.get('/api/events')
    def events():
        after = number(request.args.get('after', '0'), 2**63 - 1)
        with station.events_lock:
            items = [event for event in station.events if event['id'] > after]
            gap = bool(station.events and after and after < station.events[0]['id'] - 1)
        kind = request.args.get('kind')
        if kind:
            session = request.args.get('session')
            scope_id = request.args.get('scope_id')
            selected = [item for item in items if item['kind'] == kind
                        and (not session or item.get('session_id') == session)
                        and (not scope_id or item.get('scope_id') == scope_id)]
            limit = number(request.args.get('limit', '50'), 4000, 1)
            newest = request.args.get('tail') == '1'
            page = selected[-limit:] if newest else selected[:limit]
            cursor = page[-1]['id'] if page else (items[-1]['id'] if items else after)
            return jsonify(events=page, gap=gap, cursor=cursor, truncated=len(selected) > limit)
        return jsonify(events=items, gap=gap)

    @app.post('/api/upload')
    def upload():
        file = request.files.get('file')
        if file is None or not file.filename:
            raise ValueError('请选择文件')
        name = Path(file.filename.replace('\\', '/')).name
        suffix = Path(name).suffix.lower()
        if suffix not in {'.flm', '.cfg', '.bin', '.hex', '.elf', '.axf'}:
            raise ValueError('不支持的文件格式')
        file_id = uuid.uuid4().hex
        path = station.storage / (file_id + suffix)
        try:
            file.save(path)
            if not path.stat().st_size:
                raise ValueError('不能加载空文件')
            with path.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            meta = dict(id=file_id, name=name, suffix=suffix, size=path.stat().st_size, sha256=digest)
            if suffix == '.flm':
                meta['algorithm'] = flm_metadata(path)
            elif suffix == '.cfg':
                path.read_text(encoding='utf-8-sig')
            elif suffix != '.bin':
                from .images import image_segments
                segments = image_segments(path)
                meta['segments'] = [{'address': address, 'size': len(data)} for address, data in segments]
            path.with_suffix('.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
        except Exception:
            path.unlink(missing_ok=True)
            raise
        station.log('已加载文件: ' + name)
        return jsonify(meta)

    @app.get('/api/axf/<file_id>')
    def axf(file_id):
        from .axf import inspect_axf
        return jsonify(inspect_axf(station.file(file_id, {'.axf', '.elf'})))

    @app.post('/api/discover')
    def discover_probes():
        from .discovery import discover
        return jsonify(probes=discover())

    @app.post('/api/connect')
    def connect():
        with station.io:
            info = station.connect(request.get_json())
            return jsonify(info=info, session_id=station.session_id)

    @app.post('/api/disconnect')
    def disconnect():
        station.disconnect()
        return jsonify(ok=True)

    @app.post('/api/flash')
    def flash():
        if station.busy:
            raise ValueError('正在烧录')
        config = request.get_json()
        if request.headers.get('X-DAP-Session'):
            if station.scope or station.rtt or config.get('previous_flash') != station.flash_job_id:
                return jsonify(error='采集或烧录状态已变更，请重新预览'), 409
            for key, suffixes in [(config['firmware'], {'.hex','.bin','.elf','.axf'}),
                                  (config['engine'].get('algorithm'), {'.cfg','.flm'})]:
                if key:
                    path = station.file(key, suffixes)
                    meta = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
                    with path.open('rb') as stream:
                        if hashlib.file_digest(stream, 'sha256').hexdigest() != meta.get('sha256'):
                            raise ValueError('文件已变更或缺少摘要，请重新上传后预览')
        return jsonify(ok=True, job_id=station.flash(config))

    @app.post('/api/memory')
    def memory():
        config = request.get_json()
        start, length = memory_range(config.get('address'), config.get('length'))
        with station.io:
            backend = station.require_target()
            # Running reads are explicit; halt leaves the target halted for a stable dump.
            if config.get('halt'):
                backend.control('halt')
            data = backend.read(start, length)
        if config.get('download'):
            return Response(data, mimetype='application/octet-stream',
                            headers={'Content-Disposition': f'attachment; filename=memory_{start:08X}.bin'})
        return jsonify(address=start, hex=data.hex(), length=len(data))

    @app.post('/api/control')
    def control():
        action = request.get_json().get('action')
        if action not in ('halt', 'resume', 'reset'):
            raise ValueError('无效的操作')
        with station.io:
            station.require_target().control(action)
            if action == 'reset':
                station.rtt = None
                station.scope = None
        return jsonify(ok=True)

    def start_scope(channels, interval):
        reads = []
        for channel in channels:
            address = channel['address']
            fmt = FORMATS[channel['type']]
            if (reads and 0x20000000 <= reads[-1][0] < 0x40000000
                    and reads[-1][0] + struct.calcsize(reads[-1][1]) == address):
                reads[-1][1] += fmt
            else:
                reads.append([address, '<' + fmt])
        station.scope = dict(channels=channels, interval_ms=interval, reads=reads,
                             id=uuid.uuid4().hex)
        station.emit('scope_config', channels=channels)

    @app.post('/api/three-phase')
    def three_phase():
        from .run_ram import load_wave
        config = request.get_json()
        with station.io:
            if station.backend or station.busy:
                raise ValueError('请先断开当前目标，再运行三相演示')
            station.connect({**config, 'backend': 'pyocd'})
            try:
                channels = load_wave(station.backend.target)
                start_scope(channels, 30)
                station.log('三相演示已在 SRAM 运行，复位可恢复 Flash 程序')
            except Exception:
                station.disconnect()
                raise
            return jsonify(ok=True, session_id=station.session_id, scope_id=station.scope['id'])

    @app.post('/api/scope')
    def scope():
        config = request.get_json()
        with station.io:
            if request.headers.get('X-DAP-Session') and station.scope and not config.get('stop'):
                raise ValueError('已有采集任务，请先确认是否停止')
            if config.get('stop'):
                if config.get('scope_id') and (not station.scope or config['scope_id'] != station.scope['id']):
                    return jsonify(error='采集任务已变更'), 409
                station.stop_scope()
                return jsonify(ok=True)
            station.require_target()
            channels = config.get('channels', [])
            if not 1 <= len(channels) <= 10:
                raise ValueError('波形需要 1 至 10 个通道')
            validated = []
            for channel in channels:
                kind = channel.get('type')
                if kind not in FORMATS:
                    raise ValueError('无效的数据类型')
                address, _ = memory_range(channel.get('address'), struct.calcsize('<' + FORMATS[kind]))
                validated.append(dict(name=str(channel.get('name', 'CH'))[:40], address=address, type=kind))
            if config.get('buffered'):
                station.start_capture(validated)
                start_scope(validated, 1)
                station.scope['buffered'] = True
            else:
                interval = number(config.get('interval_ms', '100'), 60000, 20)
                start_scope(validated, interval)
            return jsonify(ok=True, scope_id=station.scope['id'])

    @app.post('/api/rtt')
    def rtt():
        config = request.get_json()
        with station.io:
            if config.get('stop'):
                station.rtt = None
                return jsonify(ok=True)
            backend = station.require_target()
            if 'send' in config:
                if not station.rtt:
                    raise ValueError('请先启动 RTT')
                data = str(config['send']).encode('utf-8')
                if len(data) > 1024:
                    raise ValueError('单次发送最多 1024 字节')
                return jsonify(written=station.rtt.write(data), requested=len(data))
            if request.headers.get('X-DAP-Session') and station.rtt:
                raise ValueError('RTT 已在采集')
            if config.get('search'):
                start, length = memory_range(config.get('address'), config.get('length'))
                address = Rtt.find(backend, start, length)
            else:
                address = number(config.get('address'))
            up = number(config.get('up_channel', '0'), 31)
            down = number(config.get('down_channel', '0'), 31)
            station.rtt = Rtt(backend, address, up, down)
            station.rtt_decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
            station.log(f'RTT 已连接: 0x{address:08X}')
        return jsonify(address=address)

    return app


def main():
    import argparse
    parser = argparse.ArgumentParser(description='ESP32 WiFi DAP 网页上位机')
    parser.add_argument('--port', type=int, default=os.getenv('DAP_SERVER_PORT', '8765'))
    parser.add_argument('--device-port', type=int, default=os.getenv('DAP_DEVICE_PORT', '4443'))
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('端口号范围为 1 到 65535')
    app = create_app()
    if not 1 <= args.device_port <= 65535 or args.device_port == args.port:
        parser.error('设备端口需为 1 至 65535 且与网页端口不同')
    app.station.hub.start(args.device_port)
    logging.getLogger('werkzeug').setLevel(logging.WARNING)
    print(f'Open http://127.0.0.1:{args.port}')
    app.run(host='127.0.0.1', port=args.port, threaded=True, debug=False, use_reloader=False)


if __name__ == '__main__':
    main()
