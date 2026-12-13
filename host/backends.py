import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time

from .images import image_segments
from .transport import make_pyocd_probe


def find_openocd():
    import shutil
    candidate = os.environ.get('OPENOCD') or shutil.which('openocd')
    if candidate:
        return Path(candidate).resolve()
    paths = sorted(Path('C:/Espressif/tools/openocd-esp32').glob('*/openocd-esp32/bin/openocd.exe'))
    return paths[-1] if paths else None


def tcl_path(path):
    # All uploaded paths are generated UUIDs inside the project directory.
    text = Path(path).resolve().as_posix()
    if any(c in text for c in '{}\n\r'):
        raise ValueError('路径包含不支持的 Tcl 字符')
    return '{' + text + '}'


def flm_metadata(path):
    from pyocd.target.pack.flash_algo import PackFlashAlgo
    from elftools.elf.elffile import ELFFile
    with Path(path).open('rb') as stream:
        if ELFFile(stream)['e_machine'] != 'EM_ARM':
            raise ValueError('FLM 必须是 ARM 算法文件')
    algo = PackFlashAlgo(str(path))
    if (algo.flash_size <= 0 or algo.page_size <= 0 or not algo.sector_sizes or
            algo.flash_start + algo.flash_size > 0x100000000 or
            any(size <= 0 for _, size in algo.sector_sizes)):
        raise ValueError('FLM FlashDevice 信息不完整或无效')
    name = algo.flash_info.name
    return {'name': name.decode(errors='replace') if isinstance(name, bytes) else str(name),
            'start': algo.flash_start, 'size': algo.flash_size, 'page_size': algo.page_size,
            'sectors': list(algo.sector_sizes)}


class OpenOcdBackend:
    def __init__(self, host, port, config, speed, workdir, log, nreset=False):
        executable = find_openocd()
        if not executable:
            raise ValueError('未找到 OpenOCD，请设置 OPENOCD 环境变量')
        self.process = None
        self.sock = None
        self.log = log
        with socket.socket() as reserve:
            reserve.bind(('127.0.0.1', 0))
            tcl_port = reserve.getsockname()[1]
        commands = [
            'bindto 127.0.0.1', f'tcl port {tcl_port}', 'telnet port disabled', 'gdb port disabled',
            'adapter driver cmsis-dap', 'cmsis-dap backend tcp',
            f'cmsis-dap tcp host {host}', f'cmsis-dap tcp port {port}',
            # This floor also applies to OpenOCD's repeated startup drain reads.
            'cmsis-dap tcp min_timeout 50', 'cmsis-dap quirk enable',
            'transport select swd', f'adapter speed {speed}',
        ]
        args = [str(executable)]
        for cmd in commands:
            args.extend(['-c', cmd])
        args.extend(['-f', str(config)])
        # Target scripts often set their own speed; apply the user's value last.
        args.extend(['-c', f'adapter speed {speed}'])
        if not nreset:
            args.extend(['-c', 'reset_config none', '-c', 'cortex_m reset_config sysresetreq'])
        args.extend(['-c', 'init'])
        self.process = subprocess.Popen(args, cwd=workdir, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

        self.last_error = None

        def drain():
            for line in iter(self.process.stdout.readline, b''):
                text = line.decode(errors='replace').rstrip()
                if text.startswith('Error:') and 'peek_socket' not in text:
                    self.last_error = text[6:].strip()
                log(text)

        threading.Thread(target=drain, daemon=True).start()
        deadline = time.monotonic() + 20
        try:
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError('OpenOCD 启动失败，请查看日志和芯片配置')
                try:
                    self.sock = socket.create_connection(('127.0.0.1', tcl_port), timeout=0.3)
                    break
                except OSError:
                    time.sleep(0.1)
            if self.sock is None:
                raise TimeoutError('OpenOCD 启动超时')
            self.sock.settimeout(120)
            self.command('targets')
            cpuid = int.from_bytes(self.read(0xe000ed00, 4), 'little')
            log(f'Cortex-M CPUID: 0x{cpuid:08X}')
        except Exception:
            self.close()
            raise

    def command(self, command):
        # Tcl RPC framing: 0x1a terminates commands and responses.
        wrapped = f'if {{[catch {{{command}}} _dap_result]}} {{set _dap_result "ERROR:$_dap_result"}}; set _dap_result'
        self.sock.sendall(wrapped.encode() + b'\x1a')
        result = bytearray()
        while not result.endswith(b'\x1a'):
            part = self.sock.recv(65536)
            if not part:
                raise ConnectionError('OpenOCD 已断开')
            result.extend(part)
            if len(result) > 8 * 1024 * 1024:
                raise ValueError('OpenOCD 响应过大')
        text = result[:-1].decode(errors='replace')
        if text.startswith('ERROR:'):
            raise RuntimeError(text[6:])
        return text

    def read(self, address, length):
        result = bytearray()
        for offset in range(0, length, 1024):
            count = min(1024, length - offset)
            text = self.command(f'read_memory {address + offset} 8 {count}')
            values = text.split()
            if len(values) != count or not all(re.fullmatch(r'(0x[0-9a-fA-F]+|[0-9]+)', v) for v in values):
                raise RuntimeError('内存读取响应无效: ' + text[:160])
            result.extend(int(v, 0) for v in values)
        return bytes(result)

    def write32(self, address, value):
        self.command(f'mww {address} {value}')

    def write(self, address, data):
        for offset in range(0, len(data), 256):
            chunk = data[offset:offset + 256]
            values = ' '.join(str(value) for value in chunk)
            self.command(f'write_memory {address + offset} 8 {{{values}}}')

    def control(self, action):
        self.command({'halt': 'halt', 'resume': 'resume', 'reset': 'reset run'}[action])

    def program(self, path, address, reset, progress):
        segments = image_segments(path, address)
        if not self.command('flash list').strip():
            raise ValueError('当前 CFG 未定义 Flash 驱动，请加载对应芯片的 CFG 或 FLM')
        self.last_error = None
        progress(0.08)
        self.command('reset init')
        progress(0.15)
        command = f'flash write_image erase {tcl_path(path)}'
        if Path(path).suffix.lower() == '.bin':
            command += f' {address} bin'
        try:
            self.command(command)
        except RuntimeError as error:
            detail = self.last_error or str(error).strip()
            if detail.lower() == 'auto erase enabled' or not detail:
                detail = 'OpenOCD 写入失败，请查看日志中的 CMSIS-DAP 和 Flash 错误'
            raise RuntimeError(detail) from error
        progress(0.8)
        self.command(f'verify_image {tcl_path(path)}' +
                     (f' {address} bin' if Path(path).suffix.lower() == '.bin' else ''))
        progress(0.98)
        if reset:
            self.command('reset run')
        return sum(len(data) for _, data in segments)

    def close(self):
        if self.sock:
            try:
                self.sock.sendall(b'shutdown\x1a')
            except OSError:
                pass
            self.sock.close()
            self.sock = None
        if self.process:
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=3)


class PyOcdBackend:
    def __init__(self, host, port, speed, target_name='cortex_m', nreset=False):
        from pyocd.core.session import Session
        self.session = Session(make_pyocd_probe(host, port), auto_open=False,
                               options={'target_override': target_name,
                                        'frequency': speed * 1000, 'connect_mode': 'attach',
                                        'resume_on_disconnect': False, 'auto_unlock': False,
                                        'reset_type': 'hw' if nreset else 'sysresetreq',
                                        'cmsis_dap.limit_packets': True})
        try:
            self.session.open()
            self.target = self.session.target
        except Exception:
            self.session.close()
            raise

    def read(self, address, length):
        return bytes(self.target.read_memory_block8(address, length))

    def write32(self, address, value):
        self.target.write32(address, value)
        self.target.flush()

    def write(self, address, data):
        self.target.write_memory_block8(address, data)
        self.target.flush()

    def control(self, action):
        if action == 'halt':
            self.target.halt()
        elif action == 'resume':
            self.target.resume()
        else:
            self.target.reset()

    def close(self):
        self.session.close()


class FlmBackend(PyOcdBackend):
    def __init__(self, host, port, path, speed, ram_start, ram_size, log, nreset=False):
        from pyocd.core.memory_map import MemoryMap, FlashRegion, RamRegion
        from pyocd.coresight.coresight_target import CoreSightTarget
        from pyocd.target import TARGET
        from pyocd.target.pack.flash_algo import PackFlashAlgo
        algo = PackFlashAlgo(str(path))
        ram = RamRegion(start=ram_start, length=ram_size, is_default=True, name='algo_ram')
        memory_map = MemoryMap(
            FlashRegion(start=algo.flash_start, length=algo.flash_size, flm=algo,
                        is_boot_memory=True, sector_size=0, name='loaded_flm'),
            ram)
        # Validate RAM placement before touching the target.
        algo.get_pyocd_flash_algo(algo.page_size, ram)

        class UserFlmTarget(CoreSightTarget):
            def __init__(self, session):
                super().__init__(session, memory_map)

        TARGET['wifi_dap_user_flm'] = UserFlmTarget
        super().__init__(host, port, speed, 'wifi_dap_user_flm', nreset)
        log('FLM 已加载: ' + str(algo.flash_info.name))

    def program(self, path, address, reset, progress):
        from pyocd.flash.loader import FlashLoader
        segments = image_segments(path, address)
        for start, data in segments:
            region = self.target.memory_map.get_region_for_address(start)
            if region is None or not region.is_flash or not region.contains_range(start=start, length=len(data)):
                raise ValueError(f'固件区域 0x{start:08X} 不在已加载 FLM 的 Flash 范围内')
        progress(0.08)
        self.target.reset_and_halt()
        progress(0.15)
        loader = FlashLoader(self.session, progress=lambda fraction: progress(0.15 + 0.64 * fraction), chip_erase='sector', smart_flash=True)
        for start, data in segments:
            loader.add_data(start, data)
        loader.commit()
        total = sum(len(data) for _, data in segments)
        verified = 0
        progress(0.8)
        # Always verify by reading back; never report success based only on upload.
        for start, data in segments:
            for offset in range(0, len(data), 4096):
                expected = data[offset:offset + 4096]
                if self.read(start + offset, len(expected)) != expected:
                    raise RuntimeError(f'烧录校验失败: 0x{start + offset:08X}')
                verified += len(expected)
                progress(0.8 + 0.17 * verified / total)
        progress(0.98)
        if reset:
            self.target.reset()
        return total

