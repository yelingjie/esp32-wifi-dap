"""Probe-side 1 ms acquisition on the reverse CMSIS-DAP connection."""
import math
import struct
import time


class Capture:
    def __init__(self, channels, formats):
        if not 1 <= len(channels) <= 10:
            raise ValueError('探针采样支持 1 至 10 个变量')
        packet = bytearray([3, len(channels)])
        fmt = '<Q'
        for channel in channels:
            code = formats[channel['type']]
            width = struct.calcsize('<' + code)
            addr = channel['address']
            if not 0x20000000 <= addr <= 0x40000000 - width or addr % min(width, 4):
                raise ValueError('探针采样需要对齐的 SRAM 变量地址（0x20000000 至 0x3FFFFFFF）')
            packet.extend(struct.pack('<IB', addr, width))
            fmt += code
        self.plan = bytes(packet)
        self.row = struct.Struct(fmt)
        self.origin = None
        self.previous = None
        self.last_packet = time.monotonic()

    def decode(self, packet):
        if len(packet) < 5 or (len(packet) - 5) % self.row.size:
            raise ValueError('探针采样包长度错误')
        error, missed = struct.unpack_from('<BI', packet)
        if error:
            raise RuntimeError(f'探针采样异常（{error}），检查 SWD 速度及变量地址')
        self.last_packet = time.monotonic()
        for stamp, *values in self.row.iter_unpack(packet[5:]):
            if self.previous is not None and stamp <= self.previous:
                raise ValueError('探针时间戳未递增')
            if self.origin is None:
                self.origin = time.time() - stamp / 1e6 - 0.1
            interval = (stamp - self.previous) / 1000 if self.previous is not None else 0
            self.previous = stamp
            yield dict(time=self.origin + stamp / 1e6, duration_ms=interval, missed=missed,
                       values=[v if math.isfinite(v) else None for v in values])
