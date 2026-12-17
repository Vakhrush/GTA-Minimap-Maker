"""Measure a generated RGBA PNG through PBM, SVG and GFX in a fresh Blender."""
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import tempfile
from time import perf_counter
import xml.etree.ElementTree as ET
import zlib

import bpy

sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('memory_test', root / '__init__.py')
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
entry = bpy.context.preferences.addons.new()
entry.module = spec.name
addon.register()
size, ffdec = sys.argv[sys.argv.index('--') + 1:]
size = int(size)
entry.preferences.jpexs_path = ffdec


def create_image(path):
    # Stream a ring, a transparent hole, threshold edges and magenta background.
    with path.open('wb') as f:
        def chunk(tag, data):
            f.write(struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data)))
        f.write(b'\x89PNG\r\n\x1a\n')
        chunk(b'IHDR', struct.pack('>2I5B', size, size, 8, 6, 0, 0, 0))
        bg = bytes((255, 0, 255, 255))
        fg = bytes((80, 100, 120, 128))
        hole = bytes((60, 81, 130, 127))
        n = size // 8
        rows = [b'\0' + bg * size, b'\0' + bg*n + fg*(6*n) + bg*n,
                b'\0' + bg*n + fg*n + hole*(4*n) + fg*n + bg*n]
        encoder = zlib.compressobj(1)
        for y in range(size):
            data = encoder.compress(rows[(0, 1, 2, 2, 2, 1, 1, 0)[y // n]])
            if data:
                chunk(b'IDAT', data)
        chunk(b'IDAT', encoder.flush())
        chunk(b'IEND', b'')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


with tempfile.TemporaryDirectory(dir=root / 'tests') as folder:
    work = Path(folder)
    png, pbm, svg = (work / name for name in ('input.png', 'mask.pbm', '3.svg'))
    create_image(png)
    from ctypes import windll, c_size_t, sizeof, byref, c_ulong, c_void_p, Structure

    class Counters(Structure):
        _fields_ = [('length', c_ulong), ('faults', c_ulong), ('peak', c_size_t),
                    ('current', c_size_t), ('rest', c_size_t * 6)]

    def memory():
        m = Counters()
        assert windll.psapi.GetProcessMemoryInfo(c_void_p(-1), byref(m), sizeof(m))
        return round(m.current / 2**20), round(m.peak / 2**20)

    initial = memory()[0]
    start = perf_counter()
    assert addon.png_mask.save_potrace_ready(png, pbm, (0, 0, 0), transparency_background=(1, 0, 1)) == (True, (size, size))
    mask_time = perf_counter() - start
    current, peak = memory()
    assert addon.svg_builder.run_potrace(pbm, svg)
    addon.svg_builder.merge_svg_layers([addon.svg_builder.solid_background((size, size), (0, 0, 0))], work / '1.svg')
    addon.gfx_builder.build_gfx(work, 'memory_test', [(3, 6, bpy.context.scene.camera)])
    total = perf_counter() - start
    xml = work / 'check.xml'
    addon.gfx_builder.run_ffdec(Path(ffdec) / 'ffdec-cli.exe', '-swf2xml', next(work.glob('*.gfx')), xml)
    records = ET.parse(xml).find(".//item[@shapeId='3']//shapeRecords")
    assert records is not None and len(records)
    print('MEMORY_RESULT', json.dumps(dict(size=size, initial=initial, peak=peak, current=current,
          mask=round(mask_time, 4), total=round(total, 3), pbm=digest(pbm), svg=digest(svg),
          gfx=hashlib.sha256(ET.tostring(records)).hexdigest())), flush=True)
addon.unregister()
