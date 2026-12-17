"""Pure geometry checks plus actual bundled Potrace output (no Blender needed)."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import time
import sys
sys.dont_write_bytecode = True
import xml.etree.ElementTree as ET

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('svg_outline', root / 'svg_outline.py')
outline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(outline)


def area(data, radius=1):
    result = outline.outline_path([data], radius)
    polygons = outline.potrace_contours(result, 0.001)
    assert all(outline._area(poly) > 0 for poly in polygons)
    return sum(outline._area(poly) for poly in polygons)


assert abs(area('M0 0L10 0L10 10L0 10Z') - 44) < 1e-7
assert abs(area('M0 0L0 10L10 10L10 0Z') - 44) < 1e-7
assert abs(area('M0 0L10 0L10 4L4 4L4 10L0 10Z') - 44) < 1e-7
hole = 'M0 0L10 0L10 10L0 10Z M3 3L3 7L7 7L7 3Z'
assert abs(area(hole) - 56) < 1e-7
# A shrinking hole is entirely filled when walls are wider than its radius.
assert abs(area(hole, 3) - (16*16-84)) < 1e-7
overlap = 'M0 0L10 0L10 10L0 10Z M11 0L21 0L21 10L11 10Z'
assert abs(area(overlap) - 76) < 1e-7
# Same winding nested contour is filled, rather than an artificial hole.
assert abs(area('M0 0L10 0L10 10L0 10Z M3 3L7 3L7 7L3 7Z') - 44) < 1e-7
assert abs(area('m0 0 10 0 0 10 -10 0z') - 44) < 1e-7


def inside(p, polygons):
    winding = 0
    for poly in polygons:
        for a, b in zip(poly, poly[1:]+poly[:1]):
            side = outline._cross(outline._sub(b, a), outline._sub(p, a))
            if a[1] <= p[1] < b[1] and side > 0:
                winding += 1
            elif b[1] <= p[1] < a[1] and side < 0:
                winding -= 1
    return winding != 0


# Independently test subtraction at sample points for diagonal/acute corners.
for path in [hole, overlap, 'M0 0L10 0L2 3L12 8L0 10Z']:
    original = outline.potrace_contours(path, .001)
    strokes = outline._stroke_polygons(original, 1)
    result = outline.potrace_contours(outline.outline_path([path], 1), .001)
    for ix in range(-5, 95):
        for iy in range(-5, 55):
            point = (ix*.25+.117, iy*.25+.081)
            expected = inside(point, strokes) and not inside(point, original)
            assert inside(point, result) == expected, (path, point)

# Preserve true curves. Square tiny bevels even at a subpath seam.
curve = 'M0 0C50 0 100 50 100 100C50 100 0 50 0 0Z'
assert outline.square_corners(curve) == curve
for path in ('M0 0L190 0L200 10L200 200L0 200Z',
             'M200 10L200 200L0 200L0 0L190 0Z',
             'M0 0L190 0C196 0 200 4 200 10L200 200L0 200Z'):
    aligned = outline.potrace_contours(outline.square_corners(path), 0.01)
    assert len(aligned) == 1 and abs(outline._area(aligned[0]) - 40000) < 0.001, aligned

# Real Potrace uses multiple relative cubic segments and group transforms.
with tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='outline_test_') as folder:
    folder = Path(folder)
    pbm, svg = folder/'shell.pbm', folder/'shell.svg'
    pixels = []
    for y in range(128):
        row = []
        for x in range(128):
            disc = (x-64)**2+(y-64)**2 < 50**2
            hole = (x-64)**2+(y-64)**2 < 15**2
            row.append('1' if disc and not hole else '0')
        pixels.append(' '.join(row))
    pbm.write_text('P1\n128 128\n'+'\n'.join(pixels))
    subprocess.run([str(root/'potrace.exe'), str(pbm), '-s', '--alphamax', '1.0',
                    '--opttolerance', '2.0', '--turdsize', '20', '-o', str(svg)], check=True)
    data = [path.attrib['d'] for path in ET.parse(svg).findall('.//{*}path')]
    start = time.perf_counter()
    result = outline.outline_path(data, .1)
    assert result and 'C' not in result
    print(f'Real Potrace cubic outline: {len(result)} bytes, {time.perf_counter()-start:.2f}s')
print('SVG_OUTLINE_TESTS_PASSED: convex/concave contours, winding, holes, overlap, acute joins, real Potrace cubics')
