"""Read firmware into address/data segments for both programmer backends."""
from pathlib import Path


def image_segments(path, base_address=None):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == '.bin':
        if base_address is None:
            raise ValueError('BIN 固件必须指定烧录地址')
        data = path.read_bytes()
        segments = [(base_address, data)]
    elif suffix == '.hex':
        from intelhex import IntelHex
        image = IntelHex(str(path))
        segments = [(start, bytes(image.tobinarray(start=start, end=end - 1)))
                    for start, end in image.segments()]
    elif suffix in ('.elf', '.axf'):
        from elftools.elf.elffile import ELFFile
        with path.open('rb') as stream:
            elf = ELFFile(stream)
            if elf['e_machine'] != 'EM_ARM':
                raise ValueError('只支持 ARM ELF/AXF 固件')
            segments = [(int(seg['p_paddr']), seg.data()) for seg in elf.iter_segments()
                        if seg['p_type'] == 'PT_LOAD' and seg['p_filesz'] > 0]
    else:
        raise ValueError('支持 BIN、HEX、ELF、AXF 固件')
    if not segments:
        raise ValueError('固件没有可烧录的数据')
    for address, data in segments:
        if address < 0 or address + len(data) > 0x100000000 or not data:
            raise ValueError('固件地址或长度无效')
    return segments
