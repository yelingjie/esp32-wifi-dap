"""SEGGER RTT control block access for 32-bit little endian Cortex-M targets."""
import struct

SIGNATURE = b'SEGGER RTT\0'


class Rtt:
    def __init__(self, backend, address, up_channel=0, down_channel=0):
        self.backend, self.address = backend, address
        header = backend.read(address, 24)
        if not header.startswith(SIGNATURE):
            raise ValueError('该地址没有 SEGGER RTT 控制块，请确认程序已初始化 RTT')
        self.up_count, self.down_count = struct.unpack_from('<II', header, 16)
        if not 1 <= self.up_count <= 32 or not 0 <= self.down_count <= 32:
            raise ValueError('RTT 通道数量无效')
        if not 0 <= up_channel < self.up_count:
            raise ValueError('RTT Up 通道不存在')
        self.up = address + 24 + up_channel * 24
        self.down = (address + 24 + self.up_count * 24 + down_channel * 24
                     if 0 <= down_channel < self.down_count else None)

    @staticmethod
    def find(backend, start, size):
        tail = b''
        for offset in range(0, size, 1024):
            block = backend.read(start + offset, min(1024, size - offset))
            data = tail + block
            index = data.find(SIGNATURE)
            while index >= 0:
                candidate = start + offset - len(tail) + index
                try:
                    Rtt(backend, candidate)
                    return candidate
                except ValueError:
                    pass
                index = data.find(SIGNATURE, index + 1)
            tail = data[-(len(SIGNATURE) - 1):]
        raise ValueError('搜索范围内未发现 RTT 控制块')

    def descriptor(self, address):
        _, buffer, size, write, read, _ = struct.unpack('<6I', self.backend.read(address, 24))
        if not buffer or not 2 <= size <= 1024 * 1024 or write >= size or read >= size:
            raise ValueError('RTT 缓冲区描述符无效或程序已复位')
        return buffer, size, write, read

    def read(self):
        buffer, size, write, read = self.descriptor(self.up)
        count = (write - read) % size
        count = min(count, 8192)
        first = min(count, size - read)
        data = self.backend.read(buffer + read, first) if first else b''
        if count > first:
            data += self.backend.read(buffer, count - first)
        if count:
            self.backend.write32(self.up + 16, (read + count) % size)
        return data

    def write(self, data):
        if self.down is None:
            raise ValueError('目标没有 RTT Down 通道')
        buffer, size, write, read = self.descriptor(self.down)
        count = min(len(data), (read - write - 1) % size)
        # Write at most two contiguous segments, then publish the host offset.
        first = min(count, size - write)
        if first:
            self.backend.write(buffer + write, data[:first])
        if count > first:
            self.backend.write(buffer, data[first:count])
        if count:
            self.backend.write32(self.down + 12, (write + count) % size)
        return count
