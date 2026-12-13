"""Generate a small valid ARM ELF FLM with functions that always fail.

Only for parsing tests. No vendor firmware or usable flash algorithm is included.
"""
import struct


def make_test_flm():
    data = bytearray(0x600)
    ident = b'\x7fELF\x01\x01\x01' + bytes(9)
    struct.pack_into('<16sHHIIIIIHHHHHH', data, 0, ident, 2, 40, 1, 1, 52,
                     0x400, 0x05000000, 52, 32, 2, 40, 6, 5)
    code = b'\x01\x20\x70\x47' * 4  # movs r0,#1; bx lr
    desc = struct.pack('<H128sHLLLLBxxxLL', 0x101, b'TEST ONLY - NEVER FLASH HARDWARE',
                       1, 0x08000000, 0x10000, 256, 0, 0xff, 100, 1000)
    desc += struct.pack('<4I', 1024, 0, 0xffffffff, 0xffffffff)
    data[0x100:0x100 + len(code)] = code
    data[0x200:0x200 + len(desc)] = desc
    struct.pack_into('<8I', data, 52, 1, 0x100, 0, 0, len(code), len(code), 5, 4)
    struct.pack_into('<8I', data, 84, 1, 0x200, 0x1000, 0x1000, len(desc), len(desc), 4, 4)
    strings = b'\0Init\0UnInit\0EraseSector\0ProgramPage\0FlashDevice\0'
    data[0x300:0x300 + len(strings)] = strings
    for i,(name,address) in enumerate([(b'Init',1),(b'UnInit',5),(b'EraseSector',9),
                                       (b'ProgramPage',13),(b'FlashDevice',0x1000)], 1):
        is_device = name == b'FlashDevice'
        struct.pack_into('<IIIBBH', data, 0x340 + i * 16, strings.index(name), address,
                         len(desc) if is_device else 4, 0x11 if is_device else 0x12, 0,
                         2 if is_device else 1)
    section_names = b'\0PrgCode\0DevDscr\0.strtab\0.symtab\0.shstrtab\0'
    data[0x3c0:0x3c0 + len(section_names)] = section_names
    sections = [
        (b'PrgCode',1,6,0,0x100,len(code),0,0,4,0),
        (b'DevDscr',1,2,0x1000,0x200,len(desc),0,0,4,0),
        (b'.strtab',3,0,0,0x300,len(strings),0,0,1,0),
        (b'.symtab',2,0,0,0x340,96,3,1,4,16),
        (b'.shstrtab',3,0,0,0x3c0,len(section_names),0,0,1,0),
    ]
    for i,section in enumerate(sections,1):
        name,*fields = section
        struct.pack_into('<10I',data,0x400+i*40,section_names.index(name),*fields)
    return bytes(data)
