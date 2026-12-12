import bpy
import locale
import math
import os
from contextlib import nullcontext

from .external_tools import complete, external_steps
from .png_mask import save_potrace_ready as _save_potrace_ready
from datetime import datetime
from functools import partial
from pathlib import Path
import shutil
import re
import tempfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from .floor_geometry import apply_floor_range, detect_floor_bounds
from .export_layers import ExportLayers, ExportPerformance
from .camera_geometry import camera_vertical_range, fit_camera, temporary_mlo_visibility, validate_export_camera
from .floor_cameras import floor_camera_name, floor_entries, linked_camera, prepare_floor_cameras, visible_floor_entries
from . import export_session
from .preferences import map_resolution, background_options
from .scene_visibility import hide_mlo_doors, hide_collisions
from .scene_state import active_preview, begin_preview, end_preview, temporary_render_settings
from .svg_outline import outline_path


def debug_enabled(category):
    addon = bpy.context.preferences.addons.get(__package__)
    return bool(
        addon and getattr(addon.preferences, "debug_info", False)
        and getattr(addon.preferences, f"debug_{category}", False)
    )


def debug_print(category, *args, **kwargs):
    if debug_enabled(category):
        print(*args, **kwargs)


POTRACE = Path(__file__).parent / 'potrace.exe'
POTRACE_TIMEOUT = 120
FFDEC_TIMEOUTS = {'-swf2xml': 60, '-xml2swf': 60, '-importShapes': 180}


def java_installed(ffdec_dir=None):
    """Best-effort check for a Java runtime that ffdec-cli.exe can use."""
    if shutil.which("java"):
        return True

    candidates = []
    for var in ("JAVA_HOME", "JRE_HOME", "JDK_HOME"):
        value = os.environ.get(var)
        if value:
            candidates.append(Path(value) / "bin" / "java.exe")
    if ffdec_dir is not None:
        candidates.append(Path(ffdec_dir) / "jre" / "bin" / "java.exe")
    if any(path.exists() for path in candidates):
        return True

    try:
        import winreg
    except ImportError:
        return False

    keys = (
        r"SOFTWARE\JavaSoft\Java Runtime Environment",
        r"SOFTWARE\JavaSoft\JRE",
        r"SOFTWARE\JavaSoft\Java Development Kit",
        r"SOFTWARE\JavaSoft\JDK",
    )
    views = (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)
    for key in keys:
        for view in views:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as handle:
                    if winreg.QueryInfoKey(handle)[0] > 0:
                        return True
            except OSError:
                continue
    return False


def decode_ffdec_output(output):
    try:
        return output.decode("utf-8")
    except UnicodeDecodeError:
        return output.decode(locale.getencoding(), errors="replace")


def ffdec_error_detail(output):
    # FFDec can log Java and XML parsing errors even when it exits with code 0.
    lines = output.splitlines()
    for index, line in enumerate(lines):
        line = line.strip()
        if line.startswith("[Fatal Error]"):
            location = line.removeprefix("[Fatal Error]").lstrip(": ")
            return f"XML parse error at {location}"
        if line == "File not found." or line.startswith(("Error:", "I/O error ", "Shapes directory does not exist:")):
            return line
        if line.startswith("WARNING: Cannot import shape "):
            return line.removeprefix("WARNING: ")

        exception = re.fullmatch(
            r'(?:Exception in thread "[^"]+" )?(?:[\w$]+\.)+([\w$]*(?:Exception|Error))(?::\s*(.*))?',
            line,
        )
        if exception:
            detail = exception[2] or exception[1]
            if index + 1 < len(lines) and lines[index + 1].strip().startswith("Message:"):
                message = lines[index + 1].strip().removeprefix("Message:").strip()
                detail = f"{detail}: {message}"
            return detail
    return ""


def run_ffdec(ffdec, *ffdec_args):
    return complete(ffdec_steps(ffdec, *ffdec_args))


def ffdec_steps(ffdec, *ffdec_args):
    stage = ffdec_args[0]
    result = yield from external_steps([str(ffdec), *map(str, ffdec_args)], timeout=FFDEC_TIMEOUTS[stage],
                          label=f'FFDec ({stage})')

    stdout = decode_ffdec_output(result.stdout)
    stderr = decode_ffdec_output(result.stderr)
    for output in (stdout, stderr):
        if output.strip():
            debug_print("gfx", f"[FFDec {stage}] {output.rstrip()}")

    code = result.returncode
    if code > 0x7FFFFFFF:
        code -= 0x100000000
    detail = ffdec_error_detail(stderr) or ffdec_error_detail(stdout)
    if code == 0 and not detail:
        return result

    if not detail:
        progress_prefixes = ("WARNING:", "INFO:", "Source file opened", "Importing character ", "Writing outfile")
        detail = next(
            (
                line for output in (stderr, stdout) for line in map(str.strip, output.splitlines())
                if line and line != "SEVERE: null" and not line.startswith(progress_prefixes)
            ),
            "",
        )
        if not detail and code == -1 and not java_installed(Path(ffdec).parent):
            detail = "Java runtime was not detected. Check that FFDec can find Java, then restart Blender"
    detail = detail or "FFDec gave no reason. Enable Debug Info and GFX & FFDec for the full command output"
    raise RuntimeError(f"FFDec failed ({stage}, exit code {code}): {detail}")


def detect_floor_ids(scene):
    """Read every Room in the target Sollumz 2.9 MLO, independent of selection."""
    ytyps = getattr(scene, 'ytyps', ())
    mlos = [a for ytyp in ytyps for a in ytyp.archetypes
            if a.type == 'sollumz_archetype_mlo']
    name = scene.mlo_name.strip()
    archetype = None
    if name:
        matches = [a for a in mlos if a.name == name]
        if len(matches) == 1:
            archetype = matches[0]
        elif len(matches) > 1:
            return [0], "Multiple MLO archetypes match MLO Name. Please use a unique MLO name and refresh again."
        else:
            return [0], "MLO Name was not found. Please enter the MLO archetype name and refresh again."
    else:
        index = getattr(scene, 'ytyp_index', -1)
        if 0 <= index < len(ytyps):
            selected = ytyps[index].selected_archetype
            if selected is not None and selected.type == 'sollumz_archetype_mlo':
                archetype = selected
        if archetype is None:
            if len(mlos) == 1:
                archetype = mlos[0]
            elif len(mlos) > 1:
                return [0], "Multiple MLO archetypes found. Please enter MLO Name manually and refresh again."
            else:
                return [0], "MLO could not be detected automatically. Please enter MLO Name manually and refresh again."
        scene.mlo_name = archetype.name

    rooms = list(archetype.rooms)
    debug_print("scene", f"[Minimap] MLO: {archetype.name}")
    debug_print("scene", f"[Minimap] Rooms / FloorIDs: {[(r.name, r.floor_id) for r in rooms]}")
    if not rooms:
        return [0], "The MLO has no Rooms. Using one default floor; assign Room FloorIDs and refresh again."
    floor_ids = sorted({room.floor_id for room in rooms})
    debug_print("scene", f"[Minimap] Detected FloorIDs: {floor_ids}")
    if any(floor_id < -1 or floor_id > 3 for floor_id in floor_ids):
        return [0], "Room FloorIDs outside -1..3 are not supported by the current GFX template. Using one default floor."
    return floor_ids, None


def export_floor_ids(scene):
    if scene.gtaminimap_floor_cameras:
        return [entry.floor_id for entry in floor_entries(scene)]
    return list(scene.get('_gtaminimap_floor_ids', [0]))


def validate_export_floors(scene, floor_ids):
    name = scene.mlo_name.strip() or scene.gtaminimap_last_camera_mlo
    if not name:
        return
    matches = [a for ytyp in getattr(scene, 'ytyps', ()) for a in ytyp.archetypes
               if a.type == 'sollumz_archetype_mlo' and a.name == name]
    if len(matches) > 1:
        raise ValueError(f'Multiple MLOs named {name}. Use a unique MLO Name and refresh.')
    if not matches:
        return  # Standalone camera setups do not require Sollumz.
    current = sorted({room.floor_id for room in matches[0].rooms}) or [0]
    if any(i < -1 or i > 3 for i in current):
        raise ValueError(f'Unsupported Room FloorIDs {current}. Use -1 through 3 and refresh.')
    if sorted(floor_ids) != current:
        raise ValueError(f'{name}: Room FloorIDs {current} differ from camera FloorIDs {floor_ids}. '
                         'Run Refresh Minimap Mode.')


def active_floor_cameras(scene):
    floor_ids = export_floor_ids(scene)
    entries = {entry.floor_id: entry for entry in floor_entries(scene)}
    cameras = []
    for floor_id in floor_ids:
        if floor_id in entries:
            obj = linked_camera(scene, entries[floor_id])
        else:
            # Older .blend files can still export their named cameras before Refresh.
            obj = scene.objects.get(floor_camera_name(floor_id))
        if obj is not None and obj.type == 'CAMERA':
            svg_index = 2 * floor_id + 3
            cameras.append((floor_id, obj, svg_index, svg_index))
    used = {camera.name for _, camera, _, _ in cameras}
    unused = sorted(obj.name for obj in scene.objects
                    if obj.type == 'CAMERA' and obj.name.startswith('MinimapCam_') and obj.name not in used)
    debug_print("scene", f"[Minimap] Active FloorIDs: {floor_ids}")
    debug_print("scene", f"[Minimap] Used cameras: {[camera.name for _, camera, _, _ in cameras]}")
    debug_print("scene", f"[Minimap] Unused cameras: {unused}")
    return cameras


def camera_setup_message(floor_id, camera, floor_bounds):
    floor_z = f"[{floor_bounds[0]:.4f}, {floor_bounds[1]:.4f}]" if floor_bounds is not None else "not detected"
    try:
        lower, upper = camera_vertical_range(camera)
        visible_z = f"[{lower:.4f}, {upper:.4f}]"
    except ValueError:
        visible_z = "unavailable"
    x, y, z = camera.matrix_world.translation
    data = camera.data
    return (
        f"[Camera Setup] FloorID {floor_id} ({camera.name}): floor Z={floor_z}, visible Z={visible_z}, "
        f"position=({x:.4f}, {y:.4f}, {z:.4f}), clip=[{data.clip_start:.4f}, {data.clip_end:.4f}], "
        f"orthographic_scale={data.ortho_scale:.4f}"
    )


def joaat(text):
    text = text.lower()

    h = 0

    for c in text:
        h += ord(c)
        h &= 0xFFFFFFFF

        h += (h << 10)
        h &= 0xFFFFFFFF

        h ^= (h >> 6)

    h += (h << 3)
    h &= 0xFFFFFFFF

    h ^= (h >> 11)

    h += (h << 15)
    h &= 0xFFFFFFFF

    return h

def update_gfx_xml(xml, mlo_name, hash_value, floor_data, author):
    xml = xml.replace("col_name", mlo_name)
    xml = xml.replace("EXAMPLE", str(hash_value))
    mlo_col = bpy.data.objects.get(mlo_name) if mlo_name else None
    mlo_x, mlo_y = mlo_col.matrix_world.translation.xy if mlo_col is not None else (0.0, 0.0)

    modify_date = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    xml = xml.replace("2014-10-29T17:03:43Z", modify_date)
    for character_id, ortho, camera in floor_data:
        # ---------- TranslateX&TranslateY ----------

        # Camera and MLO can have different parents and delta transforms.
        camera_x, camera_y = camera.matrix_world.translation.xy
        move_x = round(-100.0 * ortho + 200.0 * (camera_x - mlo_x))
        move_y = round(-100.0 * ortho - 200.0 * (camera_y - mlo_y))

        pattern = (
            rf'(<item type="PlaceObject2Tag" characterId="{character_id}".*?'
            r'<matrix[^>]*translateX=")-?\d+(\.\d+)?'
            r'(" translateY=")-?\d+(\.\d+)?(")'
        )

        xml = re.sub(
            pattern,
            rf'\g<1>{move_x}\g<3>{move_y}\g<5>',
            xml,
            flags=re.DOTALL
        )

        # ---------- Scale ----------

        BOUND_SCALE = 20480.0
        scale = (ortho * 200.0) / BOUND_SCALE

        pattern = (
            rf'(<item type="PlaceObject2Tag" characterId="{character_id}".*?'
            r'scaleX=")-?\d+(\.\d+)?'
            r'(" scaleY=")-?\d+(\.\d+)?(")'
        )

        xml = re.sub(
            pattern,
            rf'\g<1>{scale:.8f}\g<3>{scale:.8f}\g<5>',
            xml,
            flags=re.DOTALL
        )

        debug_print("gfx", f"[GFX] translate = ({move_x}, {move_y})")
        debug_print("gfx", f"[GFX] scale = {scale:.8f}")

    if author:
        # FFDec stores the XMP document inside an XML attribute. Character
        # references also preserve backslashes through FFDec's string decoding.
        publisher = escape(
            author,
            {'"': "&quot;", "'": "&apos;", "\\": "&#92;", "\t": "&#9;", "\n": "&#10;", "\r": "&#13;"},
        )
        xml = xml.replace(
            "&lt;dc:publisher&gt;Bigbigdog&lt;/dc:publisher&gt;",
            f"&lt;dc:publisher&gt;{escape(publisher)}&lt;/dc:publisher&gt;",
            1,
        )

    return xml


def verify_ffdec_shape_import(result, shape_ids):
    count = re.search(rb"^(\d+) shapes successfully imported\r?$", result.stdout, re.MULTILINE)
    if count is None:
        raise RuntimeError("FFDec did not report the -importShapes result. Enable Debug Info and GFX & FFDec for details")

    reported_files = set(result.stdout.splitlines())
    missing_files = [
        f"{shape_id}.svg" for shape_id in sorted(shape_ids)
        if f"Importing character {shape_id} from file {shape_id}.svg".encode("ascii") not in reported_files
    ]
    imported_count = int(count[1])
    if imported_count != len(shape_ids):
        detail = f"FFDec imported {imported_count} of {len(shape_ids)} expected SVG shapes"
        if missing_files:
            detail += f". No import confirmation for {', '.join(missing_files)}"
        raise RuntimeError(detail)
    if missing_files:
        raise RuntimeError(f"FFDec did not confirm importing {', '.join(missing_files)}")


def ffdec_path(prefs):
    folder = getattr(prefs, 'jpexs_path', '')
    if not folder.strip():
        raise ValueError('Set JPEXS Folder in the add-on preferences to the folder containing ffdec-cli.exe.')
    executable = Path(bpy.path.abspath(folder)) / 'ffdec-cli.exe'
    if not executable.is_file():
        raise FileNotFoundError(f'FFDec was not found at {executable}. Check JPEXS Folder in the add-on preferences.')
    return executable


def export_directory(prefs):
    configured_path = getattr(prefs, 'output_path', '')
    blend_path = Path(bpy.data.filepath) if bpy.data.filepath else None
    if configured_path.strip():
        directory = Path(bpy.path.abspath(configured_path))
        if not directory.is_dir():
            raise NotADirectoryError(f'Output Path is not an existing folder ({directory}). Check the add-on preferences.')
    else:
        directory = blend_path.parent if blend_path else Path.cwd()
    blend_name = blend_path.stem if blend_path else 'Untitled'
    return directory.resolve() / f'Minimap_{blend_name}'


def build_gfx(target_dir, mlo_name, floor_data, *, output_dir=None, performance=None):
    return complete(gfx_steps(target_dir, mlo_name, floor_data, output_dir=output_dir, performance=performance))


def gfx_steps(target_dir, mlo_name, floor_data, *, output_dir=None, performance=None):
    measure = performance.measure if performance is not None else nullcontext
    prefs = bpy.context.preferences.addons[__package__].preferences
    author = getattr(prefs, 'author', '')
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", author):
        raise ValueError(
            "Author contains a character that XML does not support. "
            "Edit the Author field in the add-on preferences"
        )
    author = author.strip()

    ffdec = ffdec_path(prefs)

    hash_value = joaat(mlo_name)
    template_gfx = Path(__file__).parent / "intEXAMPLE.gfx"
    final_gfx = (output_dir or target_dir) / f"int{hash_value}.gfx"
    shape_ids = {1, *(item[0] for item in floor_data)}

    with tempfile.TemporaryDirectory(prefix="minimap_gfx_", dir=target_dir, ignore_cleanup_errors=True) as temp:
        work_dir = Path(temp)
        temp_xml = work_dir / "template.xml"
        temp_swf = work_dir / "template.swf"
        staged_gfx = work_dir / "result.gfx"
        shapes_dir = work_dir / "shapes"
        shapes_dir.mkdir()
        # Stage only the SVGs for this export, including the background slot.
        for shape_id in sorted(shape_ids):
            filename = f"{shape_id}.svg"
            shutil.copy2(target_dir / filename, shapes_dir / filename)

        yield 'FFDec: SWF to XML'
        with measure('FFDec SWF to XML'):
            yield from ffdec_steps(ffdec, "-swf2xml", template_gfx, temp_xml)
        if not temp_xml.is_file() or not temp_xml.stat().st_size:
            raise RuntimeError('FFDec (-swf2xml) did not produce XML.')
        try:
            ET.parse(temp_xml)
        except ET.ParseError as exc:
            raise RuntimeError(f'FFDec (-swf2xml) produced invalid XML: {exc}') from exc
        xml = update_gfx_xml(temp_xml.read_text(encoding="utf-8"), mlo_name, hash_value, floor_data, author)
        temp_xml.write_text(xml, encoding="utf-8")
        yield 'FFDec: XML to SWF'
        with measure('FFDec XML to SWF'):
            yield from ffdec_steps(ffdec, "-xml2swf", temp_xml, temp_swf)
        if not temp_swf.is_file() or not temp_swf.stat().st_size:
            raise RuntimeError('FFDec (-xml2swf) did not produce a movie.')
        yield 'FFDec: Import Shapes'
        with measure('FFDec Import Shapes'):
            result = yield from ffdec_steps(ffdec, "-importShapes", temp_swf, staged_gfx, shapes_dir)
        verify_ffdec_shape_import(result, shape_ids)

        if not staged_gfx.is_file():
            raise RuntimeError("FFDec did not write the output GFX file")
        with staged_gfx.open("rb") as stream:
            header = stream.read(8)
        # The bundled template is uncompressed, so its GFX length is the file size.
        if (len(header) != 8 or header[:3] != b"GFX" or staged_gfx.stat().st_size <= 8
                or int.from_bytes(header[4:], "little") != staged_gfx.stat().st_size):
            raise RuntimeError("FFDec produced an invalid or incomplete GFX file")

        staged_gfx.replace(final_gfx)
    debug_print("gfx", f"[GFX] Created: {final_gfx}")


def source_directory(target_dir, name):
    # An unnamed legacy SVG-only export has no associated camera group.
    if name and (name.endswith(('.', ' ')) or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
                 or (os.name == 'nt' and os.path.isreserved(name))):
        raise ValueError("MLO Name must be a valid folder name for SVG export.")
    return target_dir / 'Sources' / name


def publish_export(target_dir, source_dir, outputs, removals):
    # Only one MLO is published per transaction, so backup filenames are unique.
    destinations = [(path, (source_dir if path.suffix == '.svg' else target_dir) / path.name)
                    for path in outputs]
    backup = target_dir / ".minimap_publish"
    try:
        backup.mkdir()
    except FileExistsError as exc:
        raise RuntimeError(f"Another export is publishing or recovery is needed in {backup}") from exc
    originals = []
    installed = []
    created = []
    try:
        keep_sources = any(path.suffix == '.svg' for path in outputs)
        for folder in dict.fromkeys((target_dir / 'Sources', source_dir)):
            if folder.is_symlink() or folder.is_junction() or (folder.exists() and not folder.is_dir()):
                raise OSError(f"Expected a regular folder: {folder}")
            if keep_sources and not folder.exists():
                folder.mkdir()
                created.append(folder)
        for dest in [dest for _, dest in destinations] + [source_dir / name for name in removals]:
            if dest.is_symlink() or (dest.exists() and not dest.is_file()):
                raise OSError(f"Expected a regular file: {dest}")
            if dest.exists():
                dest.replace(backup / dest.name)
                originals.append(dest)
        for path, dest in destinations:
            path.replace(dest)
            installed.append(dest)
    except Exception:
        try:
            for dest in reversed(installed):
                if dest not in originals:
                    dest.unlink()
            for dest in reversed(originals):
                (backup / dest.name).replace(dest)
            for folder in reversed(created):
                folder.rmdir()
        except OSError as exc:
            raise RuntimeError(f"Rollback incomplete. Recover previous files from {backup}: {exc}") from exc
        backup.rmdir()
        raise
    shutil.rmtree(backup)


def _clamp_color_tuple(col, length=4):
    """Ensure color tuple components are within 0.0-1.0 and return requested length."""
    if col is None:
        return tuple([0.0] * length)
    # convert to list of floats
    try:
        vals = [float(x) for x in col]
    except Exception:
        vals = [0.0] * length

    # extend or trim
    if len(vals) < length:
        vals = vals + [1.0] * (length - len(vals))
    else:
        vals = vals[:length]

    # clamp
    for i in range(len(vals)):
        v = vals[i]
        if v < 0.0:
            v = 0.0
        if v > 1.0:
            v = 1.0
        vals[i] = v

    return tuple(vals)


def get_object_hierarchy(root_object):
    """Return a flat list of the root object and all its recursive children."""
    if root_object is None:
        return []
    return [root_object, *root_object.children_recursive]


def run_potrace(pbm_path, svg_path):
    return complete(potrace_steps(pbm_path, svg_path))


def potrace_steps(pbm_path, svg_path):
    result = yield from external_steps(
        [
            str(POTRACE), str(pbm_path), "-s", "--alphamax", "1.0",
            "--opttolerance", "2.0", "--turdsize", "20", "-o", str(svg_path),
        ],
        label='Potrace', timeout=POTRACE_TIMEOUT,
    )
    diagnostics = decode_ffdec_output(result.stderr or result.stdout).strip()
    if result.returncode != 0:
        reason = f": {diagnostics}" if diagnostics else ""
        raise RuntimeError(f"Potrace exited with code {result.returncode}{reason}")
    if not svg_path.is_file() or svg_path.stat().st_size == 0:
        raise RuntimeError("Potrace did not write an SVG")
    debug_print("svg", f"[Potrace] SVG created: {svg_path}")
    return True


def linear_to_srgb(c):
    if c <= 0.0031308:
        return 12.92 * c
    return 1.055 * (c ** (1.0 / 2.4)) - 0.055


def svg_color_to_hex(color):
    r = int(round(linear_to_srgb(color[0]) * 255))
    g = int(round(linear_to_srgb(color[1]) * 255))
    b = int(round(linear_to_srgb(color[2]) * 255))

    r = max(0, min(255, r))
    g = max(0, min(255, g))
    b = max(0, min(255, b))

    return f"#{r:02X}{g:02X}{b:02X}"


def recolor_svg(svg_path, color):
    hex_color = svg_color_to_hex(color)
    content = svg_path.read_text(encoding="utf-8")
    svg_path.write_text(content.replace('fill="#000000"', f'fill="{hex_color}"'), encoding="utf-8")
    debug_print("svg", f"[SVG] Recolored: {svg_path} -> {hex_color}")


def merge_svg_layers(svg_files, output_svg):
    all_groups = []
    viewbox = "0 0 2048 2048"
    for svg_file in svg_files:
        content = svg_file.read_text(encoding="utf-8")
        root = ET.fromstring(content)
        if root.tag.rsplit('}', 1)[-1] != 'svg':
            raise ValueError(f"{svg_file.name} does not contain an SVG")
        viewbox = root.get('viewBox', viewbox)
        all_groups.extend(re.findall(r"<g.*?</g>", content, flags=re.DOTALL))

    root = _write_svg_groups(output_svg, viewbox, all_groups)
    debug_print("svg", f"[SVG] Merged: {output_svg}")
    return root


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


def write_solid_background(svg_path, size, color):
    width, height = size
    group = (f'<g fill="{svg_color_to_hex(color)}" stroke="none">'
             f'<path d="M0 0H{width}V{height}H0Z"/></g>')
    _write_svg_groups(svg_path, f'0 0 {width} {height}', [group])


def add_shell_walls(shell_svg, walls_svg, thickness, color):
    """Bake the outward shell stroke into filled vector geometry for GFX."""
    if thickness <= 0.0:
        return
    root = ET.fromstring(shell_svg.read_text(encoding='utf-8'))
    additions = []
    for group in root.findall('.//{*}g'):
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
    if not additions:
        return
    if walls_svg.is_file():
        content = walls_svg.read_text(encoding='utf-8')
        content = content.replace('</svg>', ''.join(additions) + '</svg>')
        walls_svg.write_text(content, encoding='utf-8')
    else:
        _write_svg_groups(walls_svg, root.get('viewBox', '0 0 2048 2048'), additions)
    debug_print("svg", f'[SVG] Added filled shell walls: {walls_svg}')


def object_is_sollumz(obj):
    """Heuristic: detect Sollumz-created objects.

    - Ignore cameras, lights, speakers, light probes.
    - For empties: consider Sollumz-only if they have a custom property mentioning 'sollum'.
    - For other object types assume they are props (Sollumz).
    """
    if obj is None:
        return False
    if obj.type in ("CAMERA", "LIGHT", "SPEAKER", "LIGHT_PROBE"):
        return False
    if obj.type == "EMPTY":
        for key in obj.keys():
            try:
                if isinstance(key, str) and "sollum" in key.lower():
                    return True
            except Exception:
                continue
        return False
    return True


def hierarchy_is_sollumz(hierarchy_objects):
    return any(object_is_sollumz(o) for o in hierarchy_objects)


class GTAMINIMAP_OT_view_camera(bpy.types.Operator):
    """Select this FloorID and enter Camera View in the current viewport"""
    bl_idname = 'gtaminimap.view_camera'
    bl_label = 'View Camera'
    floor_id: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        scene = context.scene
        space = context.space_data
        if not space or space.type != 'VIEW_3D':
            space = next((a.spaces.active for a in context.screen.areas if a.type == 'VIEW_3D'), None)
        entry = next((e for e in visible_floor_entries(scene) if e.floor_id == self.floor_id), None)
        if entry is None or space is None or space.region_3d is None:
            self.report({'WARNING'}, 'A linked floor camera and 3D viewport are required.')
            return {'CANCELLED'}
        scene.gtaminimap_selected_floor = self.floor_id
        scene.camera = entry.camera
        if space.use_local_camera:
            space.camera = entry.camera
        space.region_3d.view_perspective = 'CAMERA'
        return {'FINISHED'}


class GTAMINIMAP_OT_fit_camera(bpy.types.Operator):
    """Fit X/Y and orthographic scale to the selected floor without changing Z or clipping"""
    bl_idname = 'gtaminimap.fit_camera'
    bl_label = 'Fit Camera'
    bl_options = {'UNDO'}
    floor_id: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        scene = context.scene
        entry = next((e for e in visible_floor_entries(scene) if e.floor_id == self.floor_id), None)
        if entry is None:
            self.report({'WARNING'}, 'Run Refresh Minimap Mode to link the selected camera.')
            return {'CANCELLED'}
        addon = context.preferences.addons.get(__package__)
        prefs = addon.preferences if addon else None
        render = scene.render
        old_size = render.resolution_x, render.resolution_y
        try:
            render.resolution_x = render.resolution_y = map_resolution(prefs)
            context.view_layer.update()
            fit_camera(context, entry.camera, margin=getattr(prefs, 'ortho_scale_margin', 1.0))
        except (RuntimeError, ValueError) as exc:
            self.report({'WARNING'}, f'FloorID {self.floor_id}: {exc}')
            return {'CANCELLED'}
        finally:
            render.resolution_x, render.resolution_y = old_size
        return {'FINISHED'}


class GTAMINIMAP_OT_open_folder(bpy.types.Operator):
    """Open the export folder or this interior's numbered SVG sources"""
    bl_idname = 'gtaminimap.open_folder'
    bl_label = 'Open Export Folder'
    sources: bpy.props.BoolProperty(default=False, options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return 'Open the current MLO source SVG folder' if properties.sources else 'Open the project export folder'

    def execute(self, context):
        addon = context.preferences.addons.get(__package__)
        try:
            path = export_directory(addon.preferences if addon else None)
            if self.sources:
                scene = context.scene
                path = source_directory(path, scene.mlo_name.strip() or scene.gtaminimap_last_camera_mlo)
            if not path.is_dir():
                self.report({'WARNING'}, f'No export folder yet. Export files first: {path}')
                return {'CANCELLED'}
            return bpy.ops.wm.path_open(filepath=str(path))
        except (ValueError, OSError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class GTAMINIMAP_OT_apply_floor_range(bpy.types.Operator):
    bl_idname = 'gtaminimap.apply_floor_range'
    bl_label = 'Apply Z Range'
    bl_description = 'Set the selected floor camera to the saved visible Z range'
    bl_options = {'REGISTER', 'UNDO'}

    floor_id: bpy.props.IntProperty(options={'HIDDEN'})

    def execute(self, context):
        scene = context.scene
        entry = next((entry for entry in floor_entries(scene) if entry.floor_id == self.floor_id), None)
        camera = linked_camera(scene, entry) if entry is not None else None
        if camera is None or entry.mode != 'MANUAL_Z':
            self.report({'WARNING'}, 'Select a linked floor camera in Manual Z mode.')
            return {'CANCELLED'}
        try:
            context.view_layer.update()
            apply_floor_range(context, camera, entry.lower_z, entry.upper_z, manual=True)
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, f'FloorID {entry.floor_id}. {exc}')
            return {'CANCELLED'}
        return {'FINISHED'}


class GTAMINIMAP_OT_prepare_scene(bpy.types.Operator):
    """Refresh Minimap Mode"""
    bl_idname = "gtaminimap.prepare_scene"
    bl_label = "Refresh Minimap Mode"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        preview = begin_preview(context.scene)
        try:
            return self.prepare_scene(context, preview)
        except Exception as exc:
            end_preview(context.scene)
            self.report({'ERROR'}, f'Minimap setup failed: {exc}')
            return {'CANCELLED'}

    def prepare_scene(self, context, preview):
        floor_ids, warning = detect_floor_ids(context.scene)
        context.scene['_gtaminimap_floor_ids'] = floor_ids
        context.scene.has_basement = -1 in floor_ids
        if warning:
            self.report({'WARNING'}, warning + ' Number of floors: 1.')

        floor_settings = prepare_floor_cameras(context.scene, floor_ids)
        context.scene.camera = next((entry.camera for entry in floor_settings if entry.floor_id == 0),
                                    floor_settings[0].camera)
        context.scene.gtaminimap_selected_floor = next(e.floor_id for e in floor_settings if e.camera == context.scene.camera)

        # Fit against the same output dimensions used by Refresh and export.
        addon_entry = context.preferences.addons.get(__package__)
        prefs = addon_entry.preferences if addon_entry else None
        shot_res = map_resolution(prefs)

        context.scene.render.resolution_x = shot_res
        context.scene.render.resolution_y = shot_res

        height_warnings = []
        floor_bounds = {}
        failed_ranges = set()
        log_scene = partial(debug_print, "scene")
        log_floor_detection = partial(debug_print, "floor_detection")
        height_offset = getattr(prefs, 'camera_height_offset', 10.0)
        context.view_layer.update()
        if not warning and any(entry.mode == 'AUTO' for entry in floor_settings):
            try:
                with temporary_mlo_visibility(context, log_scene):
                    floor_bounds, height_warnings = detect_floor_bounds(
                        context, floor_ids, log_floor_detection, height_offset)
            except Exception as exc:
                height_warnings.append("Automatic camera height setup could not be completed. Check the MLO collision mesh.")
                log_floor_detection(f"[Minimap heights] Analysis error: {exc}")

        for entry in floor_settings:
            floor_id = entry.floor_id
            manual = entry.mode == 'MANUAL_Z'
            bounds = (entry.lower_z, entry.upper_z) if manual else floor_bounds.get(floor_id)
            if bounds is None:
                continue
            try:
                apply_floor_range(context, entry.camera, *bounds, manual=manual, height_offset=height_offset,
                                  margin=getattr(prefs, 'camera_clipping_margin', 1.0))
                floor_bounds[floor_id] = bounds
            except (ValueError, RuntimeError) as exc:
                failed_ranges.add(floor_id)
                height_warnings.append(f"FloorID {floor_id}: camera range unchanged: {exc}.")

        if not warning:
            # If no automatic height was found, retain the camera's existing range for framing.
            for entry in floor_settings:
                floor_id = entry.floor_id
                if floor_id in failed_ranges:
                    continue
                try:
                    fit_camera(context, entry.camera, margin=getattr(prefs, 'ortho_scale_margin', 1.0))
                    context.view_layer.update()
                except Exception as exc:
                    height_warnings.append(f"FloorID {floor_id}: camera X/Y and scale unchanged: {exc}.")
        for message in height_warnings:
            self.report({'WARNING'}, f"Number of floors: {len(floor_ids)}. {message}")

        bg_color = _clamp_color_tuple(getattr(prefs, 'background_color', (66.0/255.0,) * 3), length=3)
        preview.apply_shading(context.screen, bg_color)

        if prefs is not None:
            entity_color = _clamp_color_tuple(prefs.entity_color)
            shell_color = _clamp_color_tuple(prefs.shell_color)
            for ytyp in getattr(context.scene, 'ytyps', ()):
                for archetype in ytyp.archetypes:
                    for entity in getattr(archetype, 'entities', ()):
                        hierarchy = get_object_hierarchy(entity.linked_object)
                        color = shell_color if any('shell' in obj.name.lower() for obj in hierarchy) else entity_color
                        for obj in hierarchy:
                            if obj.type in ('MESH', 'CURVE', 'SURFACE', 'META', 'EMPTY'):
                                try:
                                    preview.set_color(obj, color)
                                except (RuntimeError, AttributeError) as exc:
                                    log_scene(f"[Minimap] Could not color {obj.name}: {exc}")

        cameras = active_floor_cameras(context.scene)
        if debug_enabled("camera"):
            context.view_layer.update()
            for floor_id, camera, _, _ in cameras:
                debug_print("camera", camera_setup_message(floor_id, camera, floor_bounds.get(floor_id)))
        if not warning and not height_warnings:
            self.report({'INFO'}, f'Number of floors: {len(floor_ids)}')
        hide_doors = getattr(prefs, 'hide_doors', True)
        auto_hide_collisions = getattr(prefs, 'auto_hide_collisions', True)
        if hide_doors or auto_hide_collisions:
            with preview.track_visibility(context.view_layer):
                if hide_doors:
                    try:
                        for message in hide_mlo_doors(context, log_scene):
                            self.report({'WARNING'}, message)
                    except Exception as exc:
                        self.report({'WARNING'}, f'Doors could not be hidden: {exc}')
                # Keep collision hiding after camera fitting and doors.
                if auto_hide_collisions:
                    message = hide_collisions(log_scene)
                    if message:
                        self.report({'WARNING'}, message)
        return {'FINISHED'}


def export_colors(prefs):
    return {
        'walls': _clamp_color_tuple(getattr(prefs, 'background_color', (66.0/255.0,) * 3)),
        'shell': _clamp_color_tuple(getattr(prefs, 'shell_color', (148.0/255.0,) * 3)),
        'entity': _clamp_color_tuple(getattr(prefs, 'entity_color', (111.0/255.0,) * 3)),
        'custom': (1.0, 1.0, 1.0, 1.0),
    }


class GTAMINIMAP_OT_make_shot(bpy.types.Operator):
    """Export the prepared minimap"""
    bl_idname = "gtaminimap.make_shot"
    bl_label = "Make Shot"
    target: bpy.props.EnumProperty(items=(
        ('AUTO', 'Automatic', 'Use GFX when MLO Name is set'),
        ('GFX', 'Create GFX', 'Build the minimap for all floors'),
        ('SVG', 'Export SVG Only', 'Save all floor SVGs without running JPEXS'),
        ('FLOOR', 'Export Current Floor SVG', 'Save only the selected floor SVG')),
        default='AUTO', options={'HIDDEN', 'SKIP_SAVE'})
    floor_id: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return {
            'GFX': 'Create a GFX for all floors using MLO Name and JPEXS',
            'SVG': 'Export all numbered SVGs without changing MLO Name or running JPEXS',
            'FLOOR': 'Export this floor only. Other floor SVGs and GFX files stay unchanged',
        }.get(properties.target, 'Export the prepared minimap')

    def invoke(self, context, event):
        return export_session.begin(self, context, self.export_steps(context))

    def modal(self, context, event):
        return export_session.modal(self, context, event)

    def cancel(self, context):
        if getattr(self, '_job', None) is export_session.active:
            export_session.stop_export()

    def render_layer(self, context, viewport, png_path, background=None):
        area, region, space = viewport
        render = context.scene.render
        shading = space.shading
        original_background = tuple(shading.background_color)
        try:
            render.filepath = str(png_path)
            render.image_settings.color_mode = 'RGBA'
            render.film_transparent = True
            if background is not None:
                shading.background_color = background

            with context.temp_override(window=context.window, area=area, region=region):
                result = bpy.ops.render.opengl(write_still=True)
            if result != {'FINISHED'}:
                raise RuntimeError(f"OpenGL render returned {result}")
            if not png_path.is_file() or png_path.stat().st_size == 0:
                raise RuntimeError("OpenGL did not write a PNG")
        finally:
            if background is not None:
                shading.background_color = original_background

    def export_floor(self, context, prefs, work_dir, viewport, svg_index, background_slot, layers):
        space = viewport[2]
        fill_background, shell_background = background_options(prefs)
        bg_color = layers.colors['walls']
        measure = layers.performance.measure
        layer_names = ['background', *layers.members]
        previous_gizmo = space.show_gizmo
        previous_overlays = space.overlay.show_overlays
        try:
            space.show_gizmo = False
            space.overlay.show_overlays = False
            with tempfile.TemporaryDirectory(prefix=f"svg_{svg_index}_", dir=work_dir, ignore_cleanup_errors=True) as folder:
                layer_dir = Path(folder)
                svg_layers = {}
                frame_size = None
                for layer, objects in layers.members.items():
                    if not objects:
                        debug_print("render", f"[Render] Skipped {layer} (no objects)")
                        continue
                    png_path = layer_dir / f"{layer}.png"
                    pbm_path = layer_dir / f"{layer}.pbm"
                    svg_path = layer_dir / f"{layer}.svg"
                    background = (1.0, 0.0, 1.0) if layer == 'walls' else None
                    stage = "visibility"
                    try:
                        debug_print("render", f"[Render] Rendering {layer}: {png_path}")
                        yield f'{layer.title()}: OpenGL render'
                        layers.switch(layer)
                        stage = "OpenGL render"
                        with measure(stage):
                            self.render_layer(context, viewport, png_path, background)
                        yield f'{layer.title()}: PNG to PBM'
                        stage = "PNG to PBM"
                        has_foreground, frame_size = _save_potrace_ready(
                            png_path, pbm_path, bg_color, transparency_background=background,
                            performance=layers.performance,
                        )
                        if not has_foreground:
                            debug_print("svg", f"[Potrace] Skipped {layer} (empty mask)")
                            continue
                        yield f'{layer.title()}: Potrace'
                        stage = "Potrace"
                        with measure(stage):
                            if not (yield from potrace_steps(pbm_path, svg_path)):
                                raise RuntimeError("No SVG was produced")
                        stage = "Potrace SVG validation"
                        with measure('SVG assembly'):
                            traced = ET.parse(svg_path).getroot()
                        if traced.tag.rsplit('}', 1)[-1] != 'svg':
                            raise ValueError("Potrace output does not contain an SVG")
                        # Potrace can discard all foreground pixels as small specks.
                        if not any(path.get('d', '').strip() for path in traced.iterfind('.//{*}path')):
                            continue
                        stage = "SVG color"
                        with measure('SVG assembly'):
                            recolor_svg(svg_path, layers.colors[layer])
                        svg_layers[layer] = svg_path
                    except Exception as exc:
                        raise RuntimeError(f"{layer} layer ({stage}): {exc}") from exc

                yield 'Assembling SVG'
                if not svg_layers:
                    raise RuntimeError("No visible geometry detected. Check camera position, clipping range and object visibility.")

                if shell_background and 'shell' in svg_layers:
                    try:
                        walls_svg = layer_dir / 'walls.svg'
                        with measure('SVG assembly'):
                            add_shell_walls(svg_layers['shell'], walls_svg,
                                            float(getattr(prefs, 'wall_thickness', 0.001)), bg_color)
                        if walls_svg.is_file():
                            svg_layers['walls'] = walls_svg
                    except Exception as exc:
                        raise RuntimeError(f"walls layer (shell outline): {exc}") from exc

                if fill_background:
                    background_svg = layer_dir / 'background.svg'
                    with measure('SVG assembly'):
                        write_solid_background(background_svg, frame_size, bg_color)
                    svg_layers['background'] = background_svg
                    debug_print("svg", f"[SVG] Generated solid background at {frame_size[0]} × {frame_size[1]}")

                final_svg = work_dir / f'{svg_index}.svg'
                with measure('SVG assembly'):
                    root = merge_svg_layers([svg_layers[layer] for layer in layer_names if layer in svg_layers], final_svg)
                # The optional solid background contributes exactly one path.
                if len(root.findall('.//{*}path')) <= int(fill_background):
                    raise RuntimeError("Merged SVG contains no visible geometry.")
                if background_slot:
                    if fill_background:
                        shutil.copyfile(svg_layers['background'], work_dir / '1.svg')
                    else:
                        merge_svg_layers([], work_dir / '1.svg')
        finally:
            space.show_gizmo = previous_gizmo
            space.overlay.show_overlays = previous_overlays

    def execute(self, context):
        if export_session.active is not None:
            self.report({'WARNING'}, 'An export is already running.')
            return {'CANCELLED'}
        return complete(GTAMINIMAP_OT_make_shot.export_steps(self, context))

    def export_steps(self, context):
        scene = context.scene
        addon = context.preferences.addons.get(__package__)
        prefs = addon.preferences if addon else None
        target = getattr(self, 'target', 'AUTO')
        name = scene.mlo_name.strip()
        if target == 'GFX' and not name:
            self.report({'WARNING'}, 'Set MLO Name before creating a GFX.')
            return {'CANCELLED'}
        mlo_name = name if target in {'AUTO', 'GFX'} else ''
        floor_cameras = active_floor_cameras(scene)
        expected_ids = export_floor_ids(scene)
        if target == 'FLOOR':
            floor_cameras = [item for item in floor_cameras if item[0] == self.floor_id]
        found_ids = {floor_id for floor_id, _, _, _ in floor_cameras}
        requested_ids = [self.floor_id] if target == 'FLOOR' else expected_ids
        missing_ids = [str(floor_id) for floor_id in requested_ids if floor_id not in found_ids]
        if missing_ids:
            self.report({'WARNING'}, f"Missing minimap cameras for FloorID {', '.join(missing_ids)}. Run Refresh Minimap Mode.")
            return {'CANCELLED'}
        if not floor_cameras:
            self.report({'WARNING'}, 'No floors are ready to export. Run Refresh Minimap Mode.')
            return {'CANCELLED'}

        try:
            validate_export_floors(scene, expected_ids)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        depsgraph = context.evaluated_depsgraph_get()
        for floor_id, camera, _, _ in floor_cameras:
            try:
                validate_export_camera(camera.evaluated_get(depsgraph))
            except ValueError as exc:
                self.report({'WARNING'}, f'FloorID {floor_id} ({camera.name}): {exc}')
                return {'CANCELLED'}

        screen = context.screen
        area = context.area
        if area is None or area.type != 'VIEW_3D':
            area = next((area for area in screen.areas if area.type == 'VIEW_3D'), None) if screen else None
        region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
        space = area.spaces.active if area else None
        if region is None or space.region_3d is None or space.region_3d.view_perspective != 'CAMERA':
            self.report({'WARNING'}, "Enable Toggle Camera View before making a shot.")
            return {'CANCELLED'}
        if space.shading.type != 'SOLID':
            self.report({'WARNING'}, "Switch the 3D viewport to Solid shading before exporting.")
            return {'CANCELLED'}
        viewport = area, region, space

        has_basement = -1 in expected_ids
        try:
            target_dir = export_directory(prefs)
            if not POTRACE.is_file() or not POTRACE.stat().st_size:
                raise ValueError(f'Potrace is missing or empty: {POTRACE}. Restore potrace.exe in the add-on folder.')
            source_dir = source_directory(target_dir, name or scene.gtaminimap_last_camera_mlo)
            if mlo_name:
                ffdec_path(prefs)
        except (OSError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}

        yield export_session.Phase('Exporting minimap', 0, 0.02, 1)
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            export_workspace = tempfile.TemporaryDirectory(prefix='.minimap_', dir=target_dir, ignore_cleanup_errors=True)
        except OSError as exc:
            self.report({'ERROR'}, f'Cannot write to the export folder {target_dir}. {exc.strerror or exc}')
            return {'CANCELLED'}

        performance = ExportPerformance(debug_enabled('performance'))
        resolution = map_resolution(prefs)
        if performance.enabled:
            print(f'[Performance] Floors: {len(floor_cameras)}, resolution: {resolution} x {resolution} '
                  f'at {scene.render.resolution_percentage}%')
        try:
            with export_workspace as folder:
                work_dir = Path(folder)
                floor_data = []
                count = len(floor_cameras)
                render_end = 0.75 if mlo_name else 0.98
                with (temporary_render_settings(scene, resolution, space),
                      ExportLayers(context, space, export_colors(prefs), performance) as layers):
                    steps_per_floor = 3 * sum(bool(group) for group in layers.members.values()) + 1
                    for index, (floor_id, camera, svg_index, character_id) in enumerate(floor_cameras):
                        try:
                            yield export_session.Phase(
                                f'Floor {index + 1} of {count}  |  FloorID {floor_id}',
                                render_end * index / count, render_end * (index + 1) / count, steps_per_floor)
                            scene.camera = camera
                            if getattr(space, 'use_local_camera', False):
                                space.camera = camera
                            yield from self.export_floor(context, prefs, work_dir, viewport, svg_index,
                                                         background_slot=bool(mlo_name) and not has_basement and index == 0,
                                                         layers=layers)
                        except Exception as exc:
                            raise RuntimeError(f"FloorID {floor_id}: {exc}") from exc
                        floor_data.append((character_id, camera.data.ortho_scale, camera))

                floor_svgs = [work_dir / f'{svg_index}.svg' for _, _, svg_index, _ in floor_cameras]
                outputs = []
                removals = []
                if mlo_name:
                    try:
                        yield export_session.Phase('Building GFX', render_end, 0.98, 3)
                        yield from gfx_steps(work_dir, mlo_name, floor_data, output_dir=work_dir, performance=performance)
                    except Exception as exc:
                        raise RuntimeError(f'GFX export failed: {exc}') from exc
                    outputs.append(work_dir / f"int{joaat(mlo_name)}.gfx")
                if not mlo_name or getattr(prefs, 'keep_source_svg', True):
                    outputs.extend(floor_svgs)
                else:
                    removals.extend(svg.name for svg in floor_svgs)
                yield export_session.Phase('Saving minimap', 0.98, 1.0, 1)
                with performance.measure('Publication'):
                    publish_export(target_dir, source_dir, outputs, removals)
        except Exception as exc:
            self.report({'ERROR'}, f'Minimap export failed: {exc}')
            return {'CANCELLED'}
        finally:
            performance.report()

        # Previous versions could leave composite PNG previews in the output.
        if mlo_name:
            for floor_id, _, _, _ in floor_cameras:
                camera_suffix = floor_camera_name(floor_id).removeprefix('MinimapCam_')
                filename = f"minimap_{camera_suffix}_{mlo_name}.png"
                if Path(filename).name == filename:
                    try:
                        (target_dir / filename).unlink(missing_ok=True)
                    except OSError as exc:
                        self.report({'WARNING'}, f'Could not remove old preview {filename}: {exc}')
        return {'FINISHED'}


class GTAMINIMAP_OT_exit_minimap_mode(bpy.types.Operator):
    """Restore the settings saved before Refresh Minimap Mode"""
    bl_idname = "gtaminimap.exit_minimap_mode"
    bl_label = "Exit Minimap Mode"
    bl_options = {'REGISTER'}

    def execute(self, context):
        if not end_preview(context.scene):
            self.report({'WARNING'}, "No minimap preview state found.")
            return {'CANCELLED'}
        self.report({'INFO'}, "Minimap mode disabled.")
        return {'FINISHED'}


class GTAMINIMAP_OT_apply_color_selected(bpy.types.Operator):
    """Apply custom paint color to selected mesh objects"""
    bl_idname = "gtaminimap.apply_color_selected"
    bl_label = "Apply Color To Selected Meshes"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        prefs = None
        try:
            prefs = context.preferences.addons.get(__package__).preferences
        except Exception:
            prefs = None

        if prefs is None:
            # Fallback: search addons for preferences that expose the expected setting
            try:
                for addon_key, addon_module in context.preferences.addons.items():
                    p = getattr(addon_module, 'preferences', None)
                    if p is not None and hasattr(p, 'custom_paint_color'):
                        prefs = p
                        break
            except Exception:
                prefs = None

        if prefs is None:
            self.report({'ERROR'}, "Addon preferences not found.")
            return {'CANCELLED'}

        color = tuple(getattr(prefs, 'custom_paint_color', (1.0, 1.0, 1.0, 1.0)))

        selected = context.selected_objects
        mesh_objs = [o for o in selected if getattr(o, 'type', None) == 'MESH']

        if not mesh_objs:
            self.report({'WARNING'}, "Please select one or more mesh objects.")
            return {'CANCELLED'}

        preview = active_preview(context.scene)
        color = _clamp_color_tuple(color)
        for obj in mesh_objs:
            try:
                debug_print("render", f"[Render] Custom paint for {obj.name}: applied={color}")
                if preview is None:
                    obj.color = color
                else:
                    preview.set_color(obj, color)
            except Exception:
                pass

        self.report({'INFO'}, f"Applied custom paint color to {len(mesh_objs)} mesh object(s).")
        return {'FINISHED'}


class GTAMINIMAP_OT_reset_colors(bpy.types.Operator):
    """Reset Minimap Colors"""
    bl_idname = "gtaminimap.reset_colors"
    bl_label = "Reset Minimap Colors"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            prefs = context.preferences.addons[__package__].preferences
        except Exception:
            self.report({'ERROR'}, "Addon preferences not found.")
            return {'CANCELLED'}

        # linear values for:
        # Entity     #6F6F6F
        # Shell      #949494
        # Background #424242

        prefs.entity_color = (
            0.158961,
            0.158961,
            0.158961,
            1.0
        )

        prefs.shell_color = (
            0.302126,
            0.302126,
            0.302126,
            1.0
        )

        prefs.background_color = (
            0.051269,
            0.051269,
            0.051269,
            1.0
        )

        self.report({'INFO'}, "Minimap colors reset.")
        return {'FINISHED'}
classes = (
    GTAMINIMAP_OT_view_camera,
    GTAMINIMAP_OT_fit_camera,
    GTAMINIMAP_OT_open_folder,
    GTAMINIMAP_OT_prepare_scene,
    GTAMINIMAP_OT_apply_floor_range,
    GTAMINIMAP_OT_make_shot,
    GTAMINIMAP_OT_apply_color_selected,
    GTAMINIMAP_OT_exit_minimap_mode,
    GTAMINIMAP_OT_reset_colors,
)
