"""Blender regression suite plus real Potrace -> filled walls -> merged SVG."""
from pathlib import Path
import runpy
import tempfile
import xml.etree.ElementTree as ET

state = runpy.run_path(str(Path(__file__).with_name('settings_blender.py')))
addon = state['addon']
op = addon.operator

with tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='filled_svg_') as folder:
    folder = Path(folder)
    shell, walls, final = (folder / name for name in ('shell.svg', 'walls.svg', '3.svg'))
    header = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2048 2048">'
    transform = 'translate(0,2048) scale(0.1,-0.1)'
    shell.write_text(header + f'<g transform="{transform}" fill="#FFFFFF" stroke="none">'
                     '<path d="M0 0L100 0L100 100L0 100Z M30 30L30 70L70 70L70 30Z"/></g></svg>')
    walls.write_text(header + f'<g transform="{transform}" fill="#000000" stroke="none"></g></svg>')
    color = (.051269, .051269, .051269, 1)
    op.add_shell_walls(shell, walls, .1, color)
    root = ET.parse(walls).getroot()
    paths = root.findall('.//{*}path')
    assert paths and not root.findall('.//{*}mask')
    group = root.findall('{*}g')[-1]
    assert group.get('fill') == op.svg_color_to_hex(color)
    assert group.get('stroke') == 'none' and group.get('transform') == transform
    outline = __import__(addon.__name__ + '.svg_outline', fromlist=['potrace_contours'])
    polygons = outline.potrace_contours(paths[0].get('d'), .001)
    assert abs(sum(outline._area(poly) for poly in polygons)-5600) < .001
    op.merge_svg_layers([shell, walls], final)
    root = ET.parse(final).getroot()
    assert len(root.findall('{*}g')) == 3
    assert all(node.get('stroke', 'none') == 'none' for node in root.iter())
    assert not root.findall('.//{*}mask')

    # An empty walls layer can skip the raster stages and still receive outlines.
    walls.unlink()
    op.add_shell_walls(shell, walls, .1, color)
    generated = ET.parse(walls).getroot()
    assert generated.get('viewBox') == '0 0 2048 2048'
    assert len(generated.findall('.//{*}path')) == len(paths)

    pbm = folder / 'shell.pbm'
    pixels = [' '.join('1' if 4 < x < 59 and 4 < y < 59 and not (24 < x < 39 and 24 < y < 39)
                       else '0' for x in range(64)) for y in range(64)]
    pbm.write_text('P1\n64 64\n'+'\n'.join(pixels))
    assert op.run_potrace(pbm, shell)
    walls.write_text(header + f'<g transform="{transform}" fill="#000000" stroke="none"></g></svg>')
    op.add_shell_walls(shell, walls, .001, color)
    op.merge_svg_layers([shell, walls], final)
    root = ET.parse(final).getroot()
    assert len(root.findall('.//{*}path')) >= 2
    assert not root.findall('.//{*}mask')
    assert all(node.get('stroke', 'none') == 'none' for node in root.iter())
print('EXPORT_REGRESSION_TESTS_PASSED: real Potrace, filled outward walls, colors/transforms, merged SVG without masks/strokes')
