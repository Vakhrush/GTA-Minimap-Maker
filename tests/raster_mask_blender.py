"""Compare Blender PNG processing with a pixel-by-pixel PBM reference."""

import importlib.util
from pathlib import Path
import struct
import sys
import tempfile
from unittest.mock import patch
from types import SimpleNamespace
import zlib

import bpy


sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('raster_mask_test', root / '__init__.py',
                                              submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
current = addon.operator

def expected_mask(source, channels):
    # Blender decodes 16-bit RGBA into premultiplied float colors.
    # Read its actual pixels, then encode each row independently of numpy.
    image = bpy.data.images.load(str(source))
    try:
        pixels = list(image.pixels)
        stride = image.channels
    finally:
        bpy.data.images.remove(image)
    data = bytearray(b'P4\n19 135\n')
    for y in reversed(range(135)):
        row = 0
        for x in range(19):
            offset = (19 * y + x) * stride
            r, g, b = pixels[offset:offset + 3]
            background = max(abs(1 - r), abs(g), abs(1 - b)) <= 1e-6
            visible = channels == 3 or (pixels[offset + 3] > 0.5 and not background)
            row |= int(visible) << (23 - x)
        data.extend(row.to_bytes(3, 'big'))
    return data


def chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def png(path, width, height, channels, depth, pixel):
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            for value in pixel(x, y):
                raw.extend(value.to_bytes(depth // 8, 'big'))
    path.write_bytes(b'\x89PNG\r\n\x1a\n' +
                     chunk(b'IHDR', struct.pack('>2I5B', width, height, depth, 6 if channels == 4 else 2, 0, 0, 0)) +
                     chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


with tempfile.TemporaryDirectory(dir=root / 'tests') as folder:
    work = Path(folder)
    for channels, depth in ((4, 8), (4, 16), (3, 8), (3, 16)):
        maximum = (1 << depth) - 1
        values = [0, 1, maximum // 2, maximum // 2 + 1, maximum - 1, maximum]

        def pixel(x, y):
            rgb = (maximum, 0, maximum) if (x + 2 * y) % 3 == 0 else (maximum // 3, x, y)
            return (*rgb, values[(x + y) % len(values)]) if channels == 4 else rgb

        source = work / 'render.png'
        new_mask = work / 'new.pbm'
        png(source, 19, 135, channels, depth, pixel)
        bg_color = 0.0, 0.0, 0.0, 1.0
        wall_bg = 1.0, 0.0, 1.0
        has_foreground, dimensions = current._save_potrace_ready(
            source, new_mask, bg_color, transparency_background=wall_bg,
        )
        assert has_foreground and dimensions == (19, 135)
        assert new_mask.read_bytes() == expected_mask(source, channels), (channels, depth)
        with patch.object(addon.png_mask, 'oiio', None):
            fallback = work / 'fallback.pbm'
            current._save_potrace_ready(source, fallback, bg_color, transparency_background=wall_bg)
            assert fallback.read_bytes() == new_mask.read_bytes()

    source.write_bytes(source.read_bytes()[:-12])
    try:
        current._save_potrace_ready(source, new_mask, bg_color)
    except ValueError as exc:
        assert 'Incomplete PNG' in str(exc)
    else:
        raise AssertionError('Truncated PNG was accepted')

    png(source, 19, 135, 4, 8, lambda x, y: (0, 0, 0, 0))
    has_foreground, dimensions = current._save_potrace_ready(source, new_mask, bg_color)
    assert not has_foreground and dimensions == (19, 135)
    assert new_mask.read_bytes() == b'P4\n19 135\n' + bytes(3 * 135)

    current.write_solid_background(work / 'fill.svg', (183, 283), (0.0, 0.0, 0.0))
    svg = current.ET.parse(work / 'fill.svg').getroot()
    assert svg.get('viewBox') == '0 0 183 283' and svg.find('.//{*}path') is not None

    scene = bpy.data.scenes.new('empty_scene')
    scene.render.resolution_x, scene.render.resolution_y = 183, 283
    scene.render.resolution_percentage = 50
    prefs = SimpleNamespace(settings_version=2, background_enabled=True, background_mode='FILL')
    viewport = SimpleNamespace(show_gizmo=True, overlay=SimpleNamespace(show_overlays=True))
    # An empty scene has no render_layer method available, so an accidental render would fail.
    try:
        context = SimpleNamespace(scene=scene)
        with current.ExportLayers(context, viewport, current.export_colors(prefs), current.ExportPerformance(False)) as layers:
            current.complete(current.GTAMINIMAP_OT_make_shot.export_floor(
                SimpleNamespace(), context, prefs, work, (None, None, viewport), 3, True, layers,
            ))
    except RuntimeError as exc:
        assert 'No visible geometry' in str(exc)
    else:
        raise AssertionError('background alone passed as floor geometry')
    assert not (work / '1.svg').exists() and not (work / '3.svg').exists()
    assert viewport.show_gizmo and viewport.overlay.show_overlays

print('RASTER_MASK_TESTS_PASSED: byte-identical PBM at 8-bit and 16-bit, RGB/RGBA, odd widths, empty masks and solid backgrounds')
