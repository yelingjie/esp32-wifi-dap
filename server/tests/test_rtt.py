import struct

from host.rtt import Rtt


class Memory:
    def __init__(self):
        self.data = bytearray(8192)

    def read(self, address, length):
        return bytes(self.data[address:address + length])

    def write32(self, address, value):
        struct.pack_into('<I', self.data, address, value)

    def write(self, address, data):
        self.data[address:address + len(data)] = data

    def close(self):
        pass


def target_rtt():
    memory = Memory()
    memory.data[100:111] = b'SEGGER RTT\0'
    struct.pack_into('<II', memory.data, 116, 1, 1)
    # Wrapped Up: read at 6, write at 2; bytes available are GHAB.
    struct.pack_into('<6I', memory.data, 124, 0, 512, 8, 2, 6, 0)
    memory.data[512:520] = b'ABCDEFGH'
    struct.pack_into('<6I', memory.data, 148, 0, 600, 8, 6, 4, 0)
    return memory


def test_rtt_wrapped_read_updates_only_host_offset():
    memory = target_rtt()
    rtt = Rtt(memory, 100)
    assert rtt.read() == b'GHAB'
    assert struct.unpack_from('<I', memory.data, 124 + 16)[0] == 2
    assert rtt.read() == b''


def test_rtt_down_wrap_preserves_one_empty_byte():
    memory = target_rtt()
    rtt = Rtt(memory, 100)
    assert rtt.write(b'123456789') == 5
    assert memory.data[600:608] == b'345\0\0\x0012'
    assert struct.unpack_from('<I', memory.data, 148 + 12)[0] == 3
    assert rtt.write(b'!') == 0


def test_rtt_find_signature_crossing_block_boundary():
    memory = target_rtt()
    memory.data[1020:1092] = memory.data[100:172]
    memory.data[100:172] = bytes(72)
    assert Rtt.find(memory, 0, 2048) == 1020
