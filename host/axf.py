"""Inspect linked ARM images without opening a probe connection."""
from elftools.elf.elffile import ELFFile
from elftools.elf.sections import SymbolTableSection


def variable_types(elf):
    result = {}
    if not elf.has_dwarf_info(strict=True):
        return result
    for unit in elf.get_dwarf_info(follow_links=False).iter_CUs():
        for die in unit.iter_DIEs():
            if die.tag != 'DW_TAG_variable' or 'DW_AT_type' not in die.attributes:
                continue
            loc = die.attributes.get('DW_AT_location')
            if not loc or loc.form not in ('DW_FORM_exprloc', 'DW_FORM_block1', 'DW_FORM_block'):
                continue
            expr = bytes(loc.value)
            if len(expr) != 5 or expr[0] != 3:  # DW_OP_addr
                continue
            typ = die.get_DIE_from_attribute('DW_AT_type')
            seen = set()
            while typ and typ.tag in ('DW_TAG_typedef', 'DW_TAG_volatile_type', 'DW_TAG_const_type',
                                      'DW_TAG_restrict_type') and typ.offset not in seen:
                seen.add(typ.offset)
                typ = typ.get_DIE_from_attribute('DW_AT_type') if 'DW_AT_type' in typ.attributes else None
            if not typ or typ.tag != 'DW_TAG_base_type':
                continue
            encoding = typ.attributes.get('DW_AT_encoding')
            size = typ.attributes.get('DW_AT_byte_size')
            name = die.attributes.get('DW_AT_name')
            if not (encoding and size and name):
                continue
            prefix = {4: 'f', 5: 'i', 6: 'i', 7: 'u', 8: 'u'}.get(encoding.value)
            fmt = f'{prefix}{size.value * 8}'
            if fmt in ('i8', 'i16', 'i32', 'u8', 'u16', 'u32', 'f32', 'f64'):
                key = int.from_bytes(expr[1:], 'little'), name.value.decode(errors='replace'), size.value
                result[key] = fmt
    return result


def inspect_axf(path):
    with path.open('rb') as stream:
        elf = ELFFile(stream)
        if (elf['e_machine'] != 'EM_ARM' or elf.elfclass != 32 or not elf.little_endian
                or elf['e_type'] != 'ET_EXEC'):
            raise ValueError('请选择已链接的 32 位小端 ARM AXF / ELF 可执行文件')
        formats = variable_types(elf)
        symbols = []
        for section in elf.iter_sections():
            if not isinstance(section, SymbolTableSection):
                continue
            for symbol in section.iter_symbols():
                kind = symbol['st_info']['type']
                index = symbol['st_shndx']
                if kind not in ('STT_OBJECT', 'STT_FUNC') or not isinstance(index, int):
                    continue
                region = elf.get_section(index)
                if not region['sh_flags'] & 2 or not symbol.name:
                    continue
                address, size = symbol['st_value'], symbol['st_size']
                symbols.append(dict(name=symbol.name, kind='变量' if kind == 'STT_OBJECT' else '函数',
                                    address=address if kind == 'STT_OBJECT' else address & ~1,
                                    size=size, section=region.name,
                                    format=formats.get((address, symbol.name, size))))
        return dict(entry=elf['e_entry'], symbols=symbols)
