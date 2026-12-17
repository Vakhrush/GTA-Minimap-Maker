"""Run with Python 3.10+ or the Python bundled with Blender on Windows."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
# The integration suite runs the geometry -> clipping -> fitting -> visibility
# -> settings chain via runpy in one shared Sollumz scene.
SUITES = {
    'floor_cameras_blender': ['FLOOR_CAMERAS'],
    'export_state_blender': ['EXPORT_STATE_TESTS', 'PALETTE_SELECTION'],
    'external_tools_blender': ['EXTERNAL_TOOLS'],
    'raster_mask_blender': ['RASTER_MASK_TESTS'],
    'contracts_blender': ['FLOOR_IDS', 'ROLLBACK', 'GFX_VALIDATION', 'GFX_OFFSETS',
                          'CAMERA_PREFLIGHT', 'HIDDEN_MESH', 'EMPTY_FLOOR', 'SOURCE_ISOLATION', 'CONTRACTS'],
    'svg_outline_test': ['SVG_OUTLINE_TESTS'],
    'export_regression_blender': [
        'FLOOR_GEOMETRY_TESTS', 'CLIP_RANGES_TESTS', 'CAMERA_FITTING_TESTS',
        'VISIBILITY_TESTS', 'SETTINGS_TESTS', 'EXPORT_REGRESSION_TESTS'],
}


def main():
    programs = Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)'))
    steam = programs / 'Steam/steamapps/common/Blender/blender.exe'
    bundled = Path(sys.executable).resolve().parents[3] / 'blender.exe'
    blender = bundled if bundled.exists() else shutil.which('blender') or steam
    extensions = Path(os.environ.get('APPDATA', '')) / 'Blender Foundation/Blender/5.3/extensions'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blender', type=Path, default=blender)
    parser.add_argument('--sollumz', type=Path, default=extensions / 'repo_sollumz_org/sollumz')
    parser.add_argument('--ffdec', type=Path, default=programs / 'FFDec')
    parser.add_argument('--benchmark', choices=['LOW', 'MEDIUM', 'HIGH', 'ULTRA'])
    args = parser.parse_args()
    if not args.blender.is_file():
        parser.error('Set --blender to the path of blender.exe')
    if not (args.sollumz / '__init__.py').is_file():
        parser.error('Set --sollumz to the installed Sollumz package directory')
    if args.benchmark and not (args.ffdec / 'ffdec-cli.exe').is_file():
        parser.error('Set --ffdec to the FFDec installation directory')
    suites = dict(SUITES)
    if args.benchmark:
        suites['modal_blender'] = ['MODAL_EXPORT_PASSED', 'PAINT_DEPTH_PASSED', 'SHELL_OCCLUSION_PASSED',
                                    'PREVIEW_PASSED', 'HEAVY_WARNING_PASSED', 'TEMPLATE_PASSED']
        suites['minimap_performance_blender'] = [
            'BENCHMARK_RESULT', 'TWO_MLO_IMPORTS_PASSED', 'EMPTY_UPPER_FLOOR_PASSED']
    passed = failed = xfails = 0
    for name, checks in suites.items():
        bench = name in ('minimap_performance_blender', 'modal_blender')
        cmd = [str(args.blender.resolve())]
        if name == 'modal_blender':
            cmd.append('--enable-event-simulate')
        if not bench:
            cmd.append('--background')
        cmd.extend(['--factory-startup', '--disable-autoexec', '--python-exit-code', '1',
                    '--python', str(HERE / (name + '.py')), '--'])
        cmd.extend([args.benchmark, str(args.ffdec.resolve())] if bench else [str(args.sollumz.resolve())])
        start = perf_counter()
        try:
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=300, encoding='utf-8', errors='replace',
                                    env=dict(os.environ, PYTHONOPTIMIZE='0', PYTHONIOENCODING='utf-8'))
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f'[FAIL] {name} {exc}')
            failed += 1
            continue
        lines = result.stdout.splitlines()
        for line in lines:
            if line.startswith('XFAIL '):
                print(line)
                xfails += 1
            elif line.startswith(('BENCHMARK_RESULT ', 'GEOMETRY_MS ', 'Blender 5.', '[Performance] ')):
                print(line)
        markers = [check if bench else check + '_PASSED' for check in checks]
        missing = [m for m in markers if not any(s.split(':')[0].split(' ')[0] == m for s in lines)]
        if result.returncode or missing:
            print(f'[FAIL] {name} exit={result.returncode} missing={missing}\n{result.stdout}')
            failed += 1
        else:
            passed += 1
            print(f'[PASS] {name} ({perf_counter() - start:.2f}s)', flush=True)
    print(f'Processes passed={passed} failed={failed} | known issues={xfails}')
    return int(bool(failed))


if __name__ == '__main__':
    sys.exit(main())
