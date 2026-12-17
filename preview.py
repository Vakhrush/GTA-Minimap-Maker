"""Local vector preview. Only the last page is kept in Blender's session directory."""

import base64
from html import escape
from pathlib import Path
import tempfile
import webbrowser

import bpy


def show(svg, name, floor_id):
    title = escape(name or 'Minimap') + f' / Floor {floor_id}'
    data = base64.b64encode(svg.read_bytes()).decode('ascii')
    template = Path(__file__).with_name('preview.html').read_text(encoding='utf-8')
    page = template.replace('{SVG_DATA}', data).replace('{TITLE}', title)
    folder = Path(bpy.app.tempdir)
    with tempfile.NamedTemporaryFile(dir=folder, suffix='.html', mode='w',
                                     encoding='utf-8', delete=False) as stream:
        stream.write(page)
    path = Path(stream.name).replace(folder / 'gtaminimap-preview.html')
    if not webbrowser.open_new_tab(path.as_uri()):
        raise RuntimeError(f'Open the preview manually: {path}')
