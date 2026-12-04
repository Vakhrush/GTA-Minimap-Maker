import bpy
import locale
import math
import os
import subprocess
from datetime import datetime
from functools import partial
from pathlib import Path
import shutil
import re
import tempfile
from xml.sax.saxutils import escape
from .floor_geometry import detect_floor_bounds, set_camera_world_height, set_camera_clipping
from .camera_geometry import camera_vertical_range, fit_camera, temporary_mlo_visibility
from .preferences import map_resolution, background_options
from .scene_visibility import hide_portal_entities, hide_collisions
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


def run_external(*args, debug_category, **kwargs):
    if not kwargs.get("capture_output") and not debug_enabled(debug_category):
        kwargs.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return subprocess.run(*args, **kwargs)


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
    stage = ffdec_args[0]
    try:
        result = run_external([str(ffdec), *map(str, ffdec_args)], debug_category="gfx", capture_output=True)
    except OSError as exc:
        raise RuntimeError(f"Could not start FFDec ({stage}): {exc}") from exc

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


def floor_camera_name(floor_id):
    return 'MinimapCam_basement' if floor_id == -1 else f'MinimapCam_{floor_id + 1}floor'


def active_floor_cameras(scene):
    floor_ids = list(scene.get('_gtaminimap_floor_ids', [0]))
    cameras = []
    for floor_id in floor_ids:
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

    modify_date = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    xml = xml.replace("2014-10-29T17:03:43Z", modify_date)
    for character_id, ortho, camera in floor_data:
        # ---------- TranslateX&TranslateY ----------

        mlo_col_x = mlo_col.location.x if mlo_col is not None else 0.0
        mlo_col_y = mlo_col.location.y if mlo_col is not None else 0.0

        move_x = int(round(-100.0 * ortho + 100.0 * (camera.location.x * 2 - mlo_col_x * 2)))
        move_y = int(round(-100.0 * ortho - 100.0 * (camera.location.y * 2 - mlo_col_y * 2)))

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


def build_gfx(target_dir, mlo_name, floor_data):
    prefs = bpy.context.preferences.addons[__package__].preferences
    author = getattr(prefs, 'author', '')
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", author):
        raise ValueError(
            "Author contains a character that XML does not support. "
            "Edit the Author field in the add-on preferences"
        )
    author = author.strip()

    ffdec = Path(bpy.path.abspath(prefs.jpexs_path)) / "ffdec-cli.exe"
    if not ffdec.is_file():
        raise FileNotFoundError(f"FFDec not found: {ffdec}")

    hash_value = joaat(mlo_name)
    template_gfx = Path(__file__).parent / "intEXAMPLE.gfx"
    final_gfx = target_dir / f"int{hash_value}.gfx"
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

        run_ffdec(ffdec, "-swf2xml", template_gfx, temp_xml)
        xml = update_gfx_xml(temp_xml.read_text(encoding="utf-8"), mlo_name, hash_value, floor_data, author)
        temp_xml.write_text(xml, encoding="utf-8")
        run_ffdec(ffdec, "-xml2swf", temp_xml, temp_swf)
        result = run_ffdec(ffdec, "-importShapes", temp_swf, staged_gfx, shapes_dir)
        verify_ffdec_shape_import(result, shape_ids)

        if not staged_gfx.is_file():
            raise RuntimeError("FFDec did not write the output GFX file")
        with staged_gfx.open("rb") as stream:
            header = stream.read(8)
        # The bundled template is uncompressed, so its GFX length is the file size.
        if len(header) != 8 or header[:3] != b"GFX" or int.from_bytes(header[4:], "little") != staged_gfx.stat().st_size:
            raise RuntimeError("FFDec produced an invalid or incomplete GFX file")

        staged_gfx.replace(final_gfx)
    debug_print("gfx", f"[GFX] Created: {final_gfx}")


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


def _save_potrace_ready(png_path, out_path, bg_color):
    """Create a Potrace-ready black/white file from a PNG.

    - png_path: Path to source PNG
    - out_path: Path to output file (with desired extension)
    - bg_color: tuple(r,g,b,a)
    - is_background: if True, pixels that are visible become black (background layer)
    """
    try:
        debug_print("svg", f"[Potrace] _save_potrace_ready start: png_path={png_path}, out_path={out_path}")
        img = None
        fp = str(png_path)
        # remove existing loaded image if any
        for existing in bpy.data.images:
            try:
                if getattr(existing, 'filepath', '') == fp or getattr(existing, 'filepath_raw', '') == fp:
                    img = existing
                    break
            except Exception:
                continue

        if img is None:
            try:
                debug_print("svg", f"[Potrace] loading image: {fp}")
                img = bpy.data.images.load(fp)
                debug_print("svg", f"[Potrace] image loaded: {fp}")
            except Exception as e:
                debug_print("svg", f"[Potrace] image load error: {e}")
                return False

        width = img.size[0]
        height = img.size[1]
        channels = img.channels
        pixels = list(img.pixels[:])

        # Build binary mask: True for object (black), False for background (white)
        mask = [False] * (width * height)
        eps = 1e-6
        for y in range(height):
            for x in range(width):
                idx = (y * width + x) * channels
                try:
                    if channels >= 4:
                        a = pixels[idx + 3]
                        # If alpha present, use it to determine foreground
                        present = (a > 0.5)
                    else:
                        r = pixels[idx]
                        g = pixels[idx + 1]
                        b = pixels[idx + 2]
                        # compare to background color: if equal => background (False), else foreground (True)
                        present = not (abs(r - bg_color[0]) <= eps and abs(g - bg_color[1]) <= eps and abs(b - bg_color[2]) <= eps)
                except Exception:
                    present = False

                mask[y * width + x] = bool(present)

        # Output
        with open(out_path, 'wb') as f:
            header = f"P4\n{width} {height}\n".encode('ascii')
            f.write(header)

            for y in reversed(range(height)):
                byte = 0
                bits = 0

                for x in range(width):
                    m = mask[y * width + x]

                    bit = 1 if m else 0

                    byte = (byte << 1) | bit
                    bits += 1

                    if bits == 8:
                        f.write(bytes([byte]))
                        byte = 0
                        bits = 0

                if bits > 0:
                    byte <<= (8 - bits)
                    f.write(bytes([byte]))


        # cleanup loaded image
        try:
            if img is not None:
                bpy.data.images.remove(img)
                debug_print("svg", f"[Potrace] removed loaded image: {fp}")
        except Exception as e:
            debug_print("svg", f"[Potrace] Export error: {e}")

        debug_print("svg", f"[Potrace] _save_potrace_ready end: out_path={out_path}")

        return True
    except Exception:
        return False


def export_potrace_ready_files(target_dir, layer_names, bg_color):
    """Export Potrace-ready PBM files for Potrace."""
    debug_print("svg", f"[Potrace] export_potrace_ready_files called with target_dir={target_dir}")

    results = {}

    for name in layer_names:
        try:
            debug_print("svg", f"[Potrace] start export for layer: {name}")

            png_fp = target_dir / f"{name}.png"
            out_fp = target_dir / f"{name}.pbm"

            debug_print("svg", f"[Potrace] Potrace output path: {out_fp}")

            is_bg = (name.lower() == "background")

            ok = _save_potrace_ready(
                png_fp,
                out_fp,
                bg_color,
            )

            results[name] = ok

            debug_print("svg", f"[Potrace] export result for {name}: {ok}")

        except Exception as e:
            debug_print("svg", f"[Potrace] Export error: {e}")
            results[name] = False

    return results


def run_potrace(pbm_path, svg_path):
    try:
        potrace_path = Path(__file__).parent / "potrace.exe"

        run_external(
            [
                str(potrace_path),
                str(pbm_path),
                "-s",
                "--alphamax", "1.0",
                "--opttolerance", "2.0",
                "--turdsize", "20",
                "-o",
                str(svg_path)
            ],
            debug_category="svg",
            check=True
        )

        debug_print("svg", f"[Potrace] SVG created: {svg_path}")
        return True

    except Exception as e:
        debug_print("svg", f"[Potrace] Error: {e}")
        return False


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
    try:
        hex_color = svg_color_to_hex(color)

        with open(svg_path, "r", encoding="utf-8") as f:
            content = f.read()

        content = content.replace(
            'fill="#000000"',
            f'fill="{hex_color}"'
        )

        with open(svg_path, "w", encoding="utf-8") as f:
            f.write(content)

        debug_print("svg", f"[SVG] Recolored: {svg_path} -> {hex_color}")

    except Exception as e:
        debug_print("svg", f"[SVG] Recolor error: {e}")


def merge_svg_layers(svg_files, output_svg):
    try:
        all_groups = []

        viewbox = "0 0 2048 2048"

        for svg_file in svg_files:
            if not svg_file.exists():
                continue

            with open(svg_file, "r", encoding="utf-8") as f:
                content = f.read()

            import re

            vb = re.search(r'viewBox="([^"]+)"', content)
            if vb:
                viewbox = vb.group(1)

            groups = re.findall(
                r"<g.*?</g>",
                content,
                flags=re.DOTALL
            )

            all_groups.extend(groups)

        with open(output_svg, "w", encoding="utf-8") as f:
            f.write(
f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg"
viewBox="{viewbox}">
'''
            )

            for group in all_groups:
                f.write(group + "\n")

            f.write("</svg>\n")

        debug_print("svg", f"[SVG] Merged: {output_svg}")

    except Exception as e:
        debug_print("svg", f"[SVG] Merge error: {e}")


def add_shell_walls(shell_svg, walls_svg, thickness, color):
    """Bake the outward shell stroke into filled vector geometry for GFX."""
    import xml.etree.ElementTree as ET
    if thickness <= 0.0:
        return
    if not shell_svg.exists() or not walls_svg.exists():
        raise ValueError('Shell/walls SVG is missing; cannot create shell walls')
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
    content = walls_svg.read_text(encoding='utf-8')
    content = content.replace('</svg>', ''.join(additions) + '</svg>')
    walls_svg.write_text(content, encoding='utf-8')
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


class GTAMINIMAP_OT_prepare_scene(bpy.types.Operator):
    """Refresh Minimap Mode"""
    bl_idname = "gtaminimap.prepare_scene"
    bl_label = "Refresh Minimap Mode"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):

        floor_ids, warning = detect_floor_ids(context.scene)
        context.scene['_gtaminimap_floor_ids'] = floor_ids
        context.scene.has_basement = -1 in floor_ids
        if warning:
            self.report({'WARNING'}, warning + ' Number of floors: 1.')

        minimap_collection = bpy.data.collections.get("Minimap")
        if minimap_collection is None:
            minimap_collection = bpy.data.collections.new("Minimap")
            context.scene.collection.children.link(minimap_collection)

        # Create missing cameras; Stage 2 updates only reliable world-space heights.
        first_camera = None

        for floor in floor_ids:
            cam_name = floor_camera_name(floor)
            cam_obj = bpy.data.objects.get(cam_name)
            if cam_obj is None:
                cam_data = bpy.data.cameras.new(name=cam_name)
                cam_data.type = 'ORTHO'

                cam_obj = bpy.data.objects.new(cam_name, cam_data)
                minimap_collection.objects.link(cam_obj)

                cam_obj.location = (
                    0.0,
                    0.0,
                    float(floor)
                )

                cam_obj.rotation_euler = (
                    0.0,
                    0.0,
                    0.0
                )

                cam_obj.lock_rotation[0] = True
                cam_obj.lock_rotation[1] = True
                cam_obj.lock_rotation[2] = True

            if first_camera is None or floor == 0:
                first_camera = cam_obj

        # Set first camera as active
        if first_camera is not None:
            context.scene.camera = first_camera

        # Fit against the same output dimensions used by Refresh and export.
        addon_entry = context.preferences.addons.get(__package__)
        prefs = addon_entry.preferences if addon_entry else None
        shot_res = map_resolution(prefs)

        context.scene.render.resolution_x = shot_res
        context.scene.render.resolution_y = shot_res

        height_warnings = []
        floor_bounds = {}
        log_scene = partial(debug_print, "scene")
        log_floor_detection = partial(debug_print, "floor_detection")
        if not warning:
            context.view_layer.update()
            try:
                with temporary_mlo_visibility(context, log_scene):
                    floor_bounds, height_warnings = detect_floor_bounds(
                        context, floor_ids, log_floor_detection, getattr(prefs, 'camera_height_offset', 10.0))
                for floor_id, (lower, upper) in floor_bounds.items():
                    camera = context.scene.objects.get(floor_camera_name(floor_id))
                    if camera is None or camera.type != 'CAMERA':
                        height_warnings.append(f"FloorID {floor_id}: minimap camera not found. Height unchanged.")
                        continue
                    camera_z = upper - getattr(prefs, 'camera_height_offset', 10.0) / 100 * (upper - lower)
                    try:
                        set_camera_world_height(camera, camera_z)
                    except (ValueError, RuntimeError) as exc:
                        height_warnings.append(f"FloorID {floor_id}: camera height unchanged: {exc}.")
                        continue
                    context.view_layer.update()
                    try:
                        set_camera_clipping(camera, lower, upper,
                                            margin=getattr(prefs, 'camera_clipping_margin', 1.0))
                    except (ValueError, RuntimeError) as exc:
                        height_warnings.append(f"FloorID {floor_id}: camera clipping unchanged: {exc}.")
            except Exception as exc:
                height_warnings.append("Automatic camera height setup could not be completed. Check the MLO collision mesh.")
                log_floor_detection(f"[Minimap heights] Analysis error: {exc}")
            # Center and fit independently using each camera's actual clipping range,
            # including a retained/manual range if height detection was unavailable.
            context.view_layer.update()
            for floor_id in floor_ids:
                camera = context.scene.objects.get(floor_camera_name(floor_id))
                if camera is None or camera.type != 'CAMERA':
                    continue
                try:
                    fit_camera(context, camera, margin=getattr(prefs, 'ortho_scale_margin', 1.0))
                    context.view_layer.update()
                except Exception as exc:
                    height_warnings.append(f"FloorID {floor_id}: camera X/Y and scale unchanged: {exc}.")
            for message in height_warnings:
                self.report({'WARNING'}, f"Number of floors: {len(floor_ids)}. {message}")

        # Save original shading settings once per session (window_manager)
        wm = context.window_manager
        wm_key = '_gtaminimap_view_backup_original'
        if wm_key not in wm and wm_key not in context.scene:
            saved_view_settings = []
            for area in context.screen.areas:
                if area.type != 'VIEW_3D':
                    continue

                for space in area.spaces:
                    if space.type != 'VIEW_3D':
                        continue

                    sh = getattr(space, 'shading', None)
                    if sh is not None:
                        sdata = {
                            'light': getattr(sh, 'light', None),
                            'color_type': getattr(sh, 'color_type', None),
                            'background_type': getattr(sh, 'background_type', None) if hasattr(sh, 'background_type') else None,
                            'background_color': _clamp_color_tuple(getattr(sh, 'background_color', (0.0, 0.0, 0.0)), length=3),
                            'show_backface_culling': getattr(sh, 'show_backface_culling', None),
                        }
                    else:
                        sdata = None

                    saved_view_settings.append(sdata)

            try:
                wm[wm_key] = saved_view_settings
            except Exception:
                # fallback to scene-level storage if wm custom props unavailable
                try:
                    context.scene[wm_key] = saved_view_settings
                except Exception:
                    pass

        # Apply required shading changes only
        prefs = None
        try:
            prefs = context.preferences.addons.get(__package__).preferences
        except Exception:
            prefs = None

        if prefs is not None:
            try:
                bg_color = tuple(getattr(prefs, 'background_color', (66.0/255.0, 66.0/255.0, 66.0/255.0, 1.0)))
            except Exception:
                bg_color = (66.0/255.0, 66.0/255.0, 66.0/255.0, 1.0)
        else:
            bg_color = (0.258823543, 0.258823543, 0.258823543, 1.0)

        for area in context.screen.areas:
            if area.type != 'VIEW_3D':
                continue

            for space in area.spaces:
                if space.type != 'VIEW_3D':
                    continue

                sh = getattr(space, 'shading', None)
                if sh is None:
                    continue

                try:
                    sh.light = 'FLAT'
                except Exception:
                    pass

                try:
                    sh.color_type = 'OBJECT'
                except Exception:
                    pass

                try:
                    if hasattr(sh, 'background_type'):
                        # always switch viewport background to the Viewport/Custom mode so background color becomes visible
                        sh.background_type = 'VIEWPORT'
                except Exception:
                    pass

                try:
                    # ensure bg_color components are normalized and within 0.0-1.0
                    c = _clamp_color_tuple(bg_color, length=3)
                    sh.background_color = (c[0], c[1], c[2])
                except Exception:
                    pass

                try:
                    sh.show_backface_culling = True
                except Exception:
                    pass

                try:
                    if hasattr(sh, 'show_cavity'):
                        sh.show_cavity = False
                except Exception:
                    pass

        # Apply entity/shell coloring to Sollumz-linked hierarchies if present
        try:
            prefs = context.preferences.addons.get(__package__).preferences
        except Exception:
            prefs = None

        if prefs is not None:
            try:
                entity_color = tuple(getattr(prefs, 'entity_color', (111.0/255.0, 111.0/255.0, 111.0/255.0, 1.0)))
            except Exception:
                entity_color = (111.0/255.0, 111.0/255.0, 111.0/255.0, 1.0)

            try:
                shell_color = tuple(getattr(prefs, 'shell_color', (148.0/255.0, 148.0/255.0, 148.0/255.0, 1.0)))
            except Exception:
                shell_color = (148.0/255.0, 148.0/255.0, 148.0/255.0, 1.0)

            # clamp colors
            entity_color = _clamp_color_tuple(entity_color, length=4)
            shell_color = _clamp_color_tuple(shell_color, length=4)

            scene = context.scene
            # Traverse ytyps/archetypes/entities if present (Sollumz structure)
            for ytyp in getattr(scene, 'ytyps', []) or []:
                for archetype in getattr(ytyp, 'archetypes', []) or []:
                    for entity in getattr(archetype, 'entities', []) or []:
                        linked = getattr(entity, 'linked_object', None)
                        if linked is None:
                            continue

                        hierarchy = get_object_hierarchy(linked)
                        if not hierarchy:
                            continue

                        # Decide whether this hierarchy should be colored as shell or entity
                        # If any object name contains 'shell' (case-insensitive) -> use shell_color
                        use_shell = False
                        try:
                            for o in hierarchy:
                                name = getattr(o, 'name', '') or ''
                                try:
                                    if 'shell' in name.lower():
                                        use_shell = True
                                        break
                                except Exception:
                                    continue
                        except Exception:
                            use_shell = False

                        color = shell_color if use_shell else entity_color

                        # Apply color to every object in the linked hierarchy
                        for obj in hierarchy:
                            try:
                                if getattr(obj, 'type', None) in ('MESH', 'CURVE', 'SURFACE', 'META') or obj.type == 'EMPTY':
                                    obj.color = (color[0], color[1], color[2], color[3])
                            except Exception:
                                continue

        cameras = active_floor_cameras(context.scene)
        if debug_enabled("camera"):
            context.view_layer.update()
            for floor_id, camera, _, _ in cameras:
                debug_print("camera", camera_setup_message(floor_id, camera, floor_bounds.get(floor_id)))
        if not warning and not height_warnings:
            self.report({'INFO'}, f'Number of floors: {len(floor_ids)}')
        if getattr(prefs, 'hide_doors', True):
            try:
                for message in hide_portal_entities(context, log_scene):
                    self.report({'WARNING'}, message)
            except Exception as exc:
                self.report({'WARNING'}, f'Doors could not be hidden: {exc}')
        # Must remain the last scene operation, after camera fitting and doors.
        if getattr(prefs, 'auto_hide_collisions', True):
            message = hide_collisions(log_scene)
            if message:
                self.report({'WARNING'}, message)
        return {'FINISHED'}


class GTAMINIMAP_OT_make_shot(bpy.types.Operator):
    """Make Shot"""
    bl_idname = "gtaminimap.make_shot"
    bl_label = "Make Shot"
    bl_options = {'REGISTER'}

    def export_floor(self, context, scene, prefs, target_dir, out_path, area_for_render, region, space_for_render, svg_index):
        timestamp = None
        try:
            fill_background, shell_background = background_options(prefs)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}

        # Validate active scene camera before starting
        cam_obj = context.scene.camera

        if cam_obj is None:
            self.report({'WARNING'}, "Active camera not found.")
            return {'CANCELLED'}

        if getattr(cam_obj, 'type', None) != 'CAMERA':
            self.report({'WARNING'}, "Active camera is not a camera object.")
            return {'CANCELLED'}

        if not getattr(cam_obj, 'name', '').startswith('MinimapCam_'):
            self.report({'WARNING'}, "Active camera must start with MinimapCam_.")
            return {'CANCELLED'}

        # Check Camera Shift <= 0
        cam_data = cam_obj.data

        eps = 1e-6

        if abs(cam_data.shift_x) > eps or abs(cam_data.shift_y) > eps:
            cam_data.shift_x = 0.0
            cam_data.shift_y = 0.0

            self.report(
                {'WARNING'},
                "Camera Shift is not supported. Shift X and Y have been reset."
            )

            return {'CANCELLED'}

        # Check Camera Rotation
        rot = cam_obj.rotation_euler

        if (
            abs(rot.x) > eps or
            abs(rot.y) > eps or
            abs(rot.z) > eps
        ):
            cam_obj.rotation_euler = (0.0, 0.0, 0.0)

            self.report(
                {'WARNING'},
                "Camera Rotation is not supported. Rotation has been reset."
            )

            return {'CANCELLED'}

        # Check current 3D view is in camera view
        try:
            current_persp = None
            if hasattr(space_for_render, 'region_3d') and space_for_render.region_3d is not None:
                current_persp = getattr(space_for_render.region_3d, 'view_perspective', None)
        except Exception:
            current_persp = None

        if current_persp != 'CAMERA':
            self.report({'WARNING'}, "Enable Toggle Camera View before making a shot.")
            return {'CANCELLED'}
        # Prepare temporary viewport state: activate active scene camera, switch to camera view and hide gizmos/overlays
        cam_obj = context.scene.camera

        # save previous UI state to restore after render
        prev_show_gizmo = getattr(space_for_render, 'show_gizmo', None)
        prev_overlay_show = None
        try:
            if hasattr(space_for_render, 'overlay') and space_for_render.overlay is not None:
                prev_overlay_show = space_for_render.overlay.show_overlays
        except Exception:
            prev_overlay_show = None

        prev_view_perspective = None
        try:
            if hasattr(space_for_render, 'region_3d') and space_for_render.region_3d is not None:
                prev_view_perspective = getattr(space_for_render.region_3d, 'view_perspective', None)
        except Exception:
            prev_view_perspective = None

        try:
            try:
                if hasattr(space_for_render, 'region_3d') and space_for_render.region_3d is not None:
                    space_for_render.region_3d.view_perspective = 'CAMERA'
            except Exception:
                pass

            try:
                if prev_show_gizmo is not None:
                    space_for_render.show_gizmo = False
            except Exception:
                pass

            try:
                if prev_overlay_show is not None and hasattr(space_for_render, 'overlay'):
                    space_for_render.overlay.show_overlays = False
            except Exception:
                pass

            # Prepare the 3D view context for temporary layer renders
            try:
                if hasattr(context, 'temp_override'):
                    render_override = context.temp_override(window=context.window, area=area_for_render, region=region, space=space_for_render)
                else:
                    render_override = None

                if render_override is not None:
                    render_ctx = render_override
                else:
                    render_ctx = None

                # save original film_transparent setting and force transparent film for layer renders when needed
                orig_film_transparent = getattr(scene.render, 'film_transparent', False)

            except Exception as e:
                self.report({'ERROR'}, f"OpenGL render failed: {e}")
                raise

            try:
                try:
                    entity_color = _clamp_color_tuple(tuple(getattr(prefs, 'entity_color', (111.0/255.0, 111.0/255.0, 111.0/255.0, 1.0))), length=4)
                except Exception:
                    entity_color = _clamp_color_tuple((111.0/255.0, 111.0/255.0, 111.0/255.0, 1.0), length=4)

                try:
                    shell_color = _clamp_color_tuple(tuple(getattr(prefs, 'shell_color', (148.0/255.0, 148.0/255.0, 148.0/255.0, 1.0))), length=4)
                except Exception:
                    shell_color = _clamp_color_tuple((148.0/255.0, 148.0/255.0, 148.0/255.0, 1.0), length=4)

                try:
                    bg_color = _clamp_color_tuple(tuple(getattr(prefs, 'background_color', (66.0/255.0, 66.0/255.0, 66.0/255.0, 1.0))), length=4)
                except Exception:
                    bg_color = _clamp_color_tuple((66.0/255.0, 66.0/255.0, 66.0/255.0, 1.0), length=4)

                scene = context.scene

                all_objects = list(bpy.data.objects)
                orig_states = {}
                for obj in all_objects:
                    orig_states[obj.name] = {
                        'hide_viewport': getattr(obj, 'hide_viewport', False),
                        'hide_render': getattr(obj, 'hide_render', False),
                        'color': _clamp_color_tuple(tuple(getattr(obj, 'color', (1.0, 1.0, 1.0, 1.0))), length=4)
                    }

                shell_set = set()
                custom_set = set()
                entity_set = set()
                walls_set = set()

                def color_matches(a, b, eps=1e-6):
                    try:
                        for i in range(3):
                            if abs(a[i] - b[i]) > eps:
                                return False
                    except Exception:
                        return False
                    return True

                for obj in all_objects:
                    try:
                        if getattr(obj, 'type', None) not in ('MESH', 'CURVE', 'SURFACE', 'META') and obj.type != 'EMPTY':
                            continue
                    except Exception:
                        continue

                    col = orig_states.get(obj.name, {}).get('color', (1.0, 1.0, 1.0, 1.0))

                    if color_matches(col, bg_color):
                        walls_set.add(obj)
                    elif color_matches(col, shell_color):
                        shell_set.add(obj)
                    elif color_matches(col, entity_color):
                        entity_set.add(obj)
                    else:
                        custom_set.add(obj)

                def render_layer(filename_path, visible_objs, transparent=True, opaque_bg=False, bg_override=None):
                    scene.render.filepath = str(filename_path)
                    debug_print("render", f"[Render] render_layer start: {filename_path}, transparent={transparent}, bg_override={bg_override}")
                    try:
                        if transparent:
                            scene.render.image_settings.color_mode = 'RGBA'
                        else:
                            scene.render.image_settings.color_mode = 'RGB'
                    except Exception:
                        pass
                    sh = None
                    orig_sh_bg = None
                    try:
                        if bg_override is not None and hasattr(space_for_render, 'shading'):
                            sh = getattr(space_for_render, 'shading')
                            if sh is not None and hasattr(sh, 'background_color'):
                                try:
                                    orig_sh_bg = tuple(getattr(sh, 'background_color'))
                                except Exception:
                                    orig_sh_bg = None
                                try:
                                    sh.background_color = (bg_override[0], bg_override[1], bg_override[2])
                                except Exception:
                                    pass
                    except Exception:
                        sh = None
                    try:
                        for o in all_objects:
                            try:
                                o.hide_viewport = True
                            except Exception:
                                pass
                    except Exception:
                        pass

                    try:
                        for o in visible_objs:
                            try:
                                o.hide_viewport = False
                            except Exception:
                                pass
                    except Exception:
                        pass

                    try:
                        if transparent:
                            try:
                                scene.render.film_transparent = True
                            except Exception:
                                pass
                        else:
                            try:
                                scene.render.film_transparent = False
                            except Exception:
                                pass
                    except Exception:
                        pass

                    try:
                        debug_print("render", f"[Render] performing OpenGL render to {filename_path}")
                        if render_ctx is not None:
                            with render_ctx:
                                bpy.ops.render.opengl(write_still=True)
                        else:
                            override = {'window': context.window, 'screen': context.screen, 'area': area_for_render, 'region': region, 'scene': scene}
                            bpy.ops.render.opengl(override, write_still=True)
                        debug_print("render", f"[Render] OpenGL render complete for {filename_path}")
                    except Exception:
                        raise
                    finally:
                        try:
                            for o in all_objects:
                                st = orig_states.get(o.name)
                                if st is not None:
                                    try:
                                        o.hide_viewport = st.get('hide_viewport', False)
                                    except Exception:
                                        pass
                        except Exception:
                            pass

                    try:
                        if transparent and filename_path is not None:
                            debug_print("render", f"[Render] post-process start for {filename_path}")
                            try:
                                if filename_path.name.lower() != 'background.png':
                                    try:
                                        img = None
                                        fp_str = str(filename_path)
                                        for existing in bpy.data.images:
                                            try:
                                                if existing.filepath == fp_str:
                                                    img = existing
                                                    break
                                            except Exception:
                                                continue
                                        if img is None:
                                            img = bpy.data.images.load(fp_str)

                                        if img.channels < 4:
                                            try:
                                                img.use_alpha = True
                                            except Exception:
                                                pass

                                        pixels = list(img.pixels[:])
                                        changed = False
                                        eps = 1e-6
                                        try:
                                            if bg_override is not None:
                                                bg = (bg_override[0], bg_override[1], bg_override[2], 1.0)
                                            else:
                                                bg = bg_color
                                        except Exception:
                                            bg = (0.0, 0.0, 0.0, 1.0)

                                        for i in range(0, len(pixels), img.channels):
                                            try:
                                                r = pixels[i]
                                                g = pixels[i+1]
                                                b = pixels[i+2]
                                            except Exception:
                                                continue

                                            if abs(r - bg[0]) <= eps and abs(g - bg[1]) <= eps and abs(b - bg[2]) <= eps:
                                                if img.channels >= 4:
                                                    if pixels[i+3] != 0.0:
                                                        pixels[i+3] = 0.0
                                                        changed = True

                                        if changed:
                                            try:
                                                img.pixels[:] = pixels
                                                img.filepath_raw = fp_str
                                                img.file_format = 'PNG'
                                                img.save()
                                            except Exception:
                                                pass

                                        try:
                                            if img is not None:
                                                bpy.data.images.remove(img)
                                                debug_print("render", f"[Render] removed loaded image after postprocess: {fp_str}")
                                        except Exception:
                                            pass
                                    except Exception:
                                        pass
                            except Exception:
                                pass
                            debug_print("render", f"[Render] post-process end for {filename_path}")
                    except Exception:
                        pass

                    try:
                        if sh is not None and orig_sh_bg is not None:
                            try:
                                sh.background_color = orig_sh_bg
                            except Exception:
                                pass
                    except Exception:
                        pass

                if fill_background:
                    try:
                        background_fp = target_dir / 'background.png'
                        render_layer(background_fp, [], transparent=False, opaque_bg=True)
                    except Exception:
                        pass

                try:
                    shell_fp = target_dir / 'shell.png'
                    render_layer(shell_fp, shell_set, transparent=True)
                except Exception:
                    pass

                try:
                    entity_fp = target_dir / 'entity.png'
                    render_layer(entity_fp, entity_set, transparent=True)
                except Exception:
                    pass

                try:
                    walls_fp = target_dir / 'walls.png'
                    render_layer(walls_fp, walls_set, transparent=True, bg_override=(1.0, 0.0, 1.0))
                except Exception:
                    pass

                try:
                    custom_fp = target_dir / 'custom.png'
                    render_layer(custom_fp, custom_set, transparent=True)
                except Exception:
                    pass

                debug_print("render", "[Render] Layered PNG export completed.")

                try:
                    layer_names = (['background'] if fill_background else []) + ['shell', 'entity', 'walls', 'custom']

                    bg_c = (0.0, 0.0, 0.0, 1.0)

                    try:
                        if prefs is not None:
                            bg_c = _clamp_color_tuple(
                                getattr(prefs, 'background_color', bg_c),
                                4
                            )
                    except Exception:
                        pass

                    export_potrace_ready_files(
                        target_dir,
                        layer_names,
                        bg_c
                    )

                    for layer in layer_names:
                        pbm_fp = target_dir / f"{layer}.pbm"
                        svg_fp = target_dir / f"{layer}.svg"

                        if pbm_fp.exists():
                            if not run_potrace(pbm_fp, svg_fp):
                                raise RuntimeError(f'Could not trace {layer} to SVG')
                            if svg_fp.exists():
                                if layer == "background":
                                    recolor_svg(svg_fp, bg_color)
                                elif layer == "shell":
                                    recolor_svg(svg_fp, shell_color)
                                elif layer == "entity":
                                    recolor_svg(svg_fp, entity_color)
                                elif layer == "walls":
                                    recolor_svg(svg_fp, bg_color)
                                elif layer == "custom":
                                    recolor_svg(svg_fp, (1.0, 1.0, 1.0, 1.0))

                    if shell_background:
                        add_shell_walls(
                            target_dir / "shell.svg",
                            target_dir / "walls.svg",
                            float(getattr(prefs, 'wall_thickness', 0.001)),
                            bg_color
                        )

                    final_svg = target_dir / f"{svg_index}.svg"

                    svg_layers = []
                    if fill_background:
                        svg_layers.append(target_dir / "background.svg")
                    svg_layers.extend([
                        target_dir / "shell.svg",
                        target_dir / "entity.svg",
                        target_dir / "walls.svg",
                        target_dir / "custom.svg",
                    ])

                    merge_svg_layers(svg_layers, final_svg)
                    if not getattr(context.scene, 'has_basement', False) and svg_index == self._first_svg_index:
                        if fill_background:
                            merge_svg_layers(
                                [
                                    target_dir / "background.svg",
                                ],
                                target_dir / "1.svg"
                            )
                        else:
                            merge_svg_layers([], target_dir / "1.svg")
                    for layer in layer_names:
                        try:
                            svg_fp = target_dir / f"{layer}.svg"

                            if svg_fp.exists():
                                svg_fp.unlink()
                                debug_print("svg", f"[Cleanup] Removed: {svg_fp}")

                        except Exception as e:
                            debug_print("svg", f"[Cleanup] SVG remove error: {e}")

                except Exception as e:
                    self.report({'ERROR'}, f'SVG export failed: {e}')
                    return {'CANCELLED'}

            except Exception as e:
                self.report({'ERROR'}, f'Layer export failed: {e}')
                return {'CANCELLED'}
        finally:
            # Raster layers are temporary inputs, never final deliverables.
            for layer in (['background'] if fill_background else []) + ['shell', 'entity', 'walls', 'custom']:
                for suffix in ('.png', '.pbm'):
                    temporary = target_dir / (layer + suffix)
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError as exc:
                        self.report({'WARNING'}, f'Could not remove temporary file {temporary.name}: {exc}')
            try:
                if prev_show_gizmo is not None:
                    space_for_render.show_gizmo = prev_show_gizmo
            except Exception:
                pass

            try:
                if prev_overlay_show is not None and hasattr(space_for_render, 'overlay'):
                    space_for_render.overlay.show_overlays = prev_overlay_show
            except Exception:
                pass

            try:
                if prev_view_perspective is not None and hasattr(space_for_render, 'region_3d') and space_for_render.region_3d is not None:
                    space_for_render.region_3d.view_perspective = prev_view_perspective
            except Exception:
                pass

        try:
            final_svg = target_dir / f'{svg_index}.svg'
            if final_svg.exists():
                # Remove this floor's preview left by an older add-on version.
                # No composite PNG is generated by the current export anymore.
                try:
                    out_path.unlink(missing_ok=True)
                except OSError as exc:
                    self.report({'WARNING'}, f'Could not remove old preview {out_path.name}: {exc}')
                debug_print("svg", f"[SVG] Minimap SVG saved to: {final_svg}")
            else:
                self.report({'ERROR'}, f"Minimap export did not produce file: {final_svg}")
                return {'CANCELLED'}
        except Exception as e:
            self.report({'ERROR'}, f"Error verifying save: {e}")
            return {'CANCELLED'}

        return {'FINISHED'}

    def execute(self, context):
        import datetime
        from pathlib import Path

        scene = context.scene

        def get_addon_preferences(ctx):
            try:
                prefs = ctx.preferences.addons.get(__package__)
                if prefs:
                    return prefs.preferences
            except Exception:
                pass
            for addon_key, addon_module in ctx.preferences.addons.items():
                try:
                    p = addon_module.preferences
                    if hasattr(p, 'shot_resolution') and hasattr(p, 'output_path'):
                        return p
                except Exception:
                    continue
            return None

        prefs = get_addon_preferences(context)
        try:
            background_options(prefs)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}

        default_res = 2048
        min_res = 1024
        shot_res = default_res

        if prefs is not None:
            try:
                shot_res = map_resolution(prefs)
            except Exception:
                shot_res = default_res

        if shot_res < min_res:
            shot_res = min_res

        out_dir = None
        if prefs is not None:
            out_path = getattr(prefs, 'output_path', '')
            if out_path:
                p = Path(bpy.path.abspath(out_path))
                if p.exists() and p.is_dir():
                    out_dir = p

        if out_dir is None:
            try:
                blend_fp = Path(bpy.data.filepath)
                if blend_fp.exists():
                    out_dir = blend_fp.parent
            except Exception:
                out_dir = None

        if out_dir is None:
            try:
                out_dir = Path(__file__).parent
            except Exception:
                out_dir = Path('.')

        timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        try:
            blend_fp = Path(bpy.data.filepath)
            blend_name = blend_fp.stem if blend_fp.exists() else None
        except Exception:
            blend_name = None

        if not blend_name:
            blend_name = 'Untitled'

        target_dir = out_dir / f"Minimap_{blend_name}"
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        scene.render.image_settings.file_format = 'PNG'
        scene.render.resolution_x = shot_res
        scene.render.resolution_y = shot_res

        area_for_render = None
        region = None
        space_for_render = None
        for area in context.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            for space in area.spaces:
                if space.type != 'VIEW_3D':
                    continue
                area_for_render = area
                space_for_render = space
                for r in area.regions:
                    if r.type == 'WINDOW':
                        region = r
                        break
                break
            if area_for_render:
                break

        mlo_name = context.scene.mlo_name.strip()

        floor_cameras = active_floor_cameras(scene)
        expected_ids = list(scene.get('_gtaminimap_floor_ids', [0]))
        if len(floor_cameras) != len(expected_ids):
            self.report({'WARNING'}, 'Minimap cameras are missing. Please run Refresh Minimap Mode first.')
            return {'CANCELLED'}
        scene.has_basement = -1 in expected_ids
        self._first_svg_index = floor_cameras[0][2]

        floor_data = []
        result = {'FINISHED'}
        for _, cam_obj, svg_index, character_id in floor_cameras:
            try:
                context.scene.camera = cam_obj
            except Exception:
                pass

            cam_name = getattr(cam_obj, 'name', '')
            if cam_name == 'MinimapCam_basement':
                filename = f"minimap_basement_{mlo_name}.png" if mlo_name else f"minimap_{timestamp}.png"
            elif cam_name == 'MinimapCam_1floor':
                filename = f"minimap_1floor_{mlo_name}.png" if mlo_name else f"minimap_{timestamp}.png"
            elif cam_name == 'MinimapCam_2floor':
                filename = f"minimap_2floor_{mlo_name}.png" if mlo_name else f"minimap_{timestamp}.png"
            elif cam_name == 'MinimapCam_3floor':
                filename = f"minimap_3floor_{mlo_name}.png" if mlo_name else f"minimap_{timestamp}.png"
            elif cam_name == 'MinimapCam_4floor':
                filename = f"minimap_4floor_{mlo_name}.png" if mlo_name else f"minimap_{timestamp}.png"
            else:
                filename = f"minimap_{timestamp}.png"

            out_path = target_dir / filename
            scene.render.filepath = str(out_path)

            result = self.export_floor(
                context,
                scene,
                prefs,
                target_dir,
                out_path,
                area_for_render,
                region,
                space_for_render,
                svg_index,
            )

            if result != {'FINISHED'}:
                return result

            floor_data.append((character_id, cam_obj.data.ortho_scale, cam_obj))

        svg_to_remove = []
        if mlo_name and floor_data:
            try:
                build_gfx(target_dir, mlo_name, floor_data)
            except Exception as e:
                detail = str(e).rstrip(".")
                self.report({'ERROR'}, f'GFX export failed: {detail}. Source SVG files were retained.')
                return {'CANCELLED'}
            if not getattr(prefs, 'keep_source_svg', True):
                svg_to_remove.extend(svg_index for _, _, svg_index, _ in floor_cameras)

        if not scene.has_basement:
            svg_to_remove.append(1)
        for svg_index in svg_to_remove:
            svg_path = target_dir / f'{svg_index}.svg'
            try:
                svg_path.unlink(missing_ok=True)
            except OSError as exc:
                self.report({'WARNING'}, f'Could not remove {svg_path.name}: {exc}')

        return result


class GTAMINIMAP_OT_exit_minimap_mode(bpy.types.Operator):
    """Restore viewport display settings saved by Make Shot For Minimap"""
    bl_idname = "gtaminimap.exit_minimap_mode"
    bl_label = "Exit Minimap Mode"
    bl_options = {'REGISTER'}

    def execute(self, context):
        # Restore only selected shading settings from the session backup saved in window_manager
        wm = context.window_manager
        wm_key = '_gtaminimap_view_backup_original'

        saved = None
        if wm_key in wm:
            saved = wm[wm_key]
        else:
            # fallback to scene-level storage
            saved = context.scene.get(wm_key)

        if not saved:
            self.report({'WARNING'}, "No minimap viewport state found.")
            return {'CANCELLED'}

        # saved is a list aligned with VIEW_3D spaces order; restore only specified shading fields
        idx = 0
        for area in context.screen.areas:
            if area.type != 'VIEW_3D':
                continue

            for space in area.spaces:
                if space.type != 'VIEW_3D':
                    continue

                if idx >= len(saved):
                    break

                sdata = saved[idx]
                idx += 1

                sh = getattr(space, 'shading', None)
                if sh is not None and sdata:
                    try:
                        if sdata.get('light') is not None:
                            sh.light = sdata.get('light')
                    except Exception:
                        pass

                    try:
                        if sdata.get('color_type') is not None:
                            sh.color_type = sdata.get('color_type')
                    except Exception:
                        pass

                    try:
                        if sdata.get('background_type') is not None and hasattr(sh, 'background_type'):
                            sh.background_type = sdata.get('background_type')
                    except Exception:
                        pass

                    try:
                        if sdata.get('background_color') is not None:
                            col = sdata.get('background_color')
                            # ensure 3-element RGB tuple where API expects
                            if hasattr(sh, 'background_color'):
                                sh.background_color = (col[0], col[1], col[2])
                    except Exception:
                        pass

                    try:
                        if sdata.get('show_backface_culling') is not None:
                            sh.show_backface_culling = sdata.get('show_backface_culling')
                    except Exception:
                        pass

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

        for obj in mesh_objs:
            try:
                c = _clamp_color_tuple(color, length=4)
                debug_print("render", f"[Render] Custom paint for {obj.name}: input={color}, applied={c}")
                obj.color = (c[0], c[1], c[2], c[3])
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
    GTAMINIMAP_OT_prepare_scene,
    GTAMINIMAP_OT_make_shot,
    GTAMINIMAP_OT_apply_color_selected,
    GTAMINIMAP_OT_exit_minimap_mode,
    GTAMINIMAP_OT_reset_colors,
)
