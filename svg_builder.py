"""Trace masks and assemble the original Potrace groups in memory."""

from contextlib import ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import re
from xml.etree import ElementTree as ET

import bpy

from .diagnostics import debug_print
from .export_layers import svg_color_to_hex
from .external_tools import complete, decode_output, external_steps
from .preferences import addon_preferences, background_options, potrace_options
from .svg_outline import outline_path, square_corners


POTRACE = Path(__file__).parent / 'potrace.exe'
POTRACE_TIMEOUT = 120


def run_potrace(pbm_path, svg_path):
    return complete(potrace_steps(pbm_path, svg_path))


def potrace_steps(pbm_path, svg_path):
    options = potrace_options(addon_preferences(bpy.context))
    result = yield from external_steps(
        [str(POTRACE), str(pbm_path), "-s", *options, "-o", str(svg_path)],
        label='Potrace', timeout=POTRACE_TIMEOUT,
    )
    diagnostics = decode_output(result.stderr or result.stdout).strip()
    if result.returncode != 0:
        reason = f": {diagnostics}" if diagnostics else ""
        raise RuntimeError(f"Potrace exited with code {result.returncode}{reason}")
    if not svg_path.is_file() or svg_path.stat().st_size == 0:
        raise RuntimeError("Potrace did not write an SVG")
    debug_print("svg", f"[Potrace] SVG created: {svg_path}")
    return True


def vectorize(paths, parallel):
    """Interleave subprocess generators on the UI thread. Each job owns its files."""
    limit = min(4, os.cpu_count() or 1) if parallel else 1
    items = list(paths.items())
    for start in range(0, len(items), limit):
        batch = items[start:start+limit]
        label = batch[0][0].title() if len(batch) == 1 else f'{len(batch)} colors'
        yield f'{label}: Potrace'
        with ExitStack() as cleanup:
            running = {}
            for key, pbm in batch:
                job = potrace_steps(pbm, pbm.with_suffix('.svg'))
                cleanup.callback(job.close)
                running[key] = job
            while running:
                for key, job in list(running.items()):
                    try:
                        next(job)
                    except StopIteration as done:
                        if not done.value:
                            raise RuntimeError(f'{key}: No SVG was produced')
                        del running[key]
                if running:
                    yield None


@dataclass
class SvgLayer:
    viewbox: str
    groups: list[str]


def read_trace(path, color, straighten=False):
    """Keep Potrace formatting and transforms intact for the final FFDec import."""
    content = path.read_text(encoding='utf-8')
    root = ET.fromstring(content)
    if root.tag.rsplit('}', 1)[-1] != 'svg':
        raise ValueError("Potrace output does not contain an SVG")
    if not any(node.get('d', '').strip() for node in root.iterfind('.//{*}path')):
        return None
    fill = f'fill="{svg_color_to_hex(color)}"'
    groups = [g.replace('fill="#000000"', fill) for g in re.findall(r"<g.*?</g>", content, flags=re.DOTALL)]
    if straighten:
        groups = [re.sub(r'(\sd=")([^"]+)"', lambda m: m[1] + square_corners(m[2]) + '"', group)
                  for group in groups]
    if not groups:
        raise ValueError('Missing Potrace groups')
    return SvgLayer(root.get('viewBox', '0 0 2048 2048'), groups)


def merge_svg_layers(layers, output_svg):
    groups = [group for layer in layers for group in layer.groups]
    viewbox = layers[-1].viewbox if layers else '0 0 2048 2048'
    return _write_svg_groups(output_svg, viewbox, groups)


def _write_svg_groups(output_svg, viewbox, groups):
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg"\n'
        f'viewBox="{viewbox}">\n'
        + ''.join(f'{group}\n' for group in groups)
        + '</svg>\n'
    )
    root = ET.fromstring(content)
    output_svg.write_text(content, encoding="utf-8")
    return root


def solid_background(size, color):
    width, height = size
    group = (f'<g fill="{svg_color_to_hex(color)}" stroke="none">'
             f'<path d="M0 0H{width}V{height}H0Z"/></g>')
    return SvgLayer(f'0 0 {width} {height}', [group])


def add_shell_walls(shell, layers, thickness, color):
    """Bake the outward shell stroke into filled vector geometry for GFX."""
    if thickness <= 0.0:
        return
    additions = []
    for text in shell.groups:
        group = ET.fromstring(text)
        paths = group.findall('{*}path')
        if not paths:
            continue
        if any(path.get('transform') for path in paths):
            raise ValueError('Unexpected per-path transform in Potrace SVG')
        data = outline_path([path.get('d', '') for path in paths], 100.0 * thickness)
        if data:
            filled = ET.Element('g', {'fill': svg_color_to_hex(color), 'stroke': 'none'})
            if group.get('transform'):
                filled.set('transform', group.get('transform'))
            ET.SubElement(filled, 'path', {'d': data, 'fill-rule': 'nonzero'})
            additions.append(ET.tostring(filled, encoding='unicode'))
    if additions:
        layers.setdefault('walls', SvgLayer(shell.viewbox, [])).groups.extend(additions)


def wall_offset(prefs, width, ortho_scale):
    thickness = getattr(prefs, 'wall_thickness', 0.001)
    # add_shell_walls historically multiplies its argument by 100. Potrace
    # uses 10 coordinates per pixel and the camera spans ortho_scale units.
    if getattr(prefs, 'world_wall_width', True) and ortho_scale:
        return thickness * width / (10 * ortho_scale)
    return thickness


def assemble_floor(layers, order, frame_size, prefs, walls_color, output, background_slot, ortho_scale=None):
    if not layers:
        raise RuntimeError("No visible geometry detected. Check camera position, clipping range and object visibility.")
    fill, outline = background_options(prefs)
    if outline and 'shell' in layers:
        try:
            add_shell_walls(layers['shell'], layers, wall_offset(prefs, frame_size[0], ortho_scale), walls_color)
        except Exception as exc:
            raise RuntimeError(f"walls layer (shell outline): {exc}") from exc
    background = [solid_background(frame_size, walls_color)] if fill else []
    ordered = background + [layers[key] for key in order if key in layers]
    root = merge_svg_layers(ordered, output)
    if len(root.findall('.//{*}path')) <= int(fill):
        raise RuntimeError("Merged SVG contains no visible geometry.")
    if background_slot:
        merge_svg_layers(background, output.with_name('1.svg'))
