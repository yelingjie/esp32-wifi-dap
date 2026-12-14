from pyocd.core.memory_map import RamRegion
from pyocd.target.pack.flash_algo import PackFlashAlgo

from host.backends import flm_metadata
from .fixtures.flm import make_test_flm


def test_flm_metadata_and_ram_allocation(tmp_path):
    path = tmp_path / 'TEST_ONLY.FLM'
    path.write_bytes(make_test_flm())
    metadata = flm_metadata(path)
    assert metadata['start'] == 0x08000000
    assert metadata['size'] == 65536
    assert metadata['page_size'] == 256
    assert metadata['sectors'] == [(0, 1024)]
    algo = PackFlashAlgo(str(path)).get_pyocd_flash_algo(256, RamRegion(start=0x20000000,length=0x5000))
    assert 0x20000000 <= algo['load_address'] < 0x20005000
    assert algo['pc_init'] & 1
    assert len(algo['instructions']) > 4
