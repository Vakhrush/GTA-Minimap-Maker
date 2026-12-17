"""Build the minimap GFX and verify FFDec output before publication."""

from contextlib import nullcontext
from datetime import UTC, datetime
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import tempfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import bpy

from .diagnostics import debug_print
from .external_tools import complete, decode_output, external_steps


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

    stdout = decode_output(result.stdout)
    stderr = decode_output(result.stderr)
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

    modify_date = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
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


# JPEXS 26.2.1 XML format 2.2. Rebuild in the export workspace if the
# template, XML or installed converter changes. Never modify the add-on at runtime.
TEMPLATE_HASH = 'd1e71e28e57a69fbb87c124ab0100de25958d289c53df830c70f9fefb9ab23c3'
XML_HASH = '631df22a3e4525b5e78002bcebbdaf08ded8b500aa33883f6026170af73ce939'
FFDEC_HASH = '090ab695053ad94cba6408574c7d7eea20ec60b6ae789ee6056a23f45106762f'


def bundled_xml(template, ffdec):
    try:
        source = template.with_suffix('.xml').read_text(encoding='utf-8')
        if (sha256(template.read_bytes()).hexdigest() == TEMPLATE_HASH
                and sha256(source.encode()).hexdigest() == XML_HASH
                and sha256(ffdec.with_name('ffdec.jar').read_bytes()).hexdigest() == FFDEC_HASH):
            return source
    except (OSError, UnicodeError):
        pass
    return None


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

        source = bundled_xml(template_gfx, ffdec)
        if source is None:
            yield 'FFDec: SWF to XML'
            with measure('FFDec SWF to XML'):
                yield from ffdec_steps(ffdec, "-swf2xml", template_gfx, temp_xml)
            if not temp_xml.is_file() or not temp_xml.stat().st_size:
                raise RuntimeError('FFDec (-swf2xml) did not produce XML.')
            try:
                source = temp_xml.read_text(encoding="utf-8")
                ET.fromstring(source)
            except ET.ParseError as exc:
                raise RuntimeError(f'FFDec (-swf2xml) produced invalid XML: {exc}') from exc
        else:
            yield 'Reading bundled template XML'
        xml = update_gfx_xml(source, mlo_name, hash_value, floor_data, author)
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
