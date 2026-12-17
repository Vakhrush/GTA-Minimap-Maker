"""Run from Python on Windows. Each scene uses a fresh Blender and real FFDec."""
from pathlib import Path
import argparse
import json
import shutil
import subprocess
import tempfile

SIZES = {100: 1, 1000: 3, 5000: 5, 10000: 5}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blender', required=True, type=Path)
    parser.add_argument('--ffdec', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--sizes', nargs='+', type=int, choices=SIZES)
    mode.add_argument('--memory', nargs='+', type=int, choices=(1024, 2048, 4096, 8192, 16384))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    # Freeze the checkout for the whole series. No dependency on Git history.
    with tempfile.TemporaryDirectory(prefix='minimap_scale_') as folder:
        snapshot = Path(folder)
        for path in [*root.glob('*.py'), root / 'potrace.exe', root / 'intEXAMPLE.gfx', root / 'intEXAMPLE.xml', root / 'preview.html']:
            shutil.copyfile(path, snapshot / path.name)
        (snapshot / 'tests').mkdir()
        script = snapshot / 'tests' / ('memory_blender.py' if args.memory else 'minimap_performance_blender.py')
        shutil.copyfile(root / 'tests' / script.name, script)
        for size in args.memory or args.sizes or SIZES:
            cmd = [str(args.blender.resolve())]
            if args.memory:
                cmd.append('--background')
            cmd += ['--factory-startup', '--disable-autoexec', '--python-exit-code', '1', '--python', str(script), '--']
            cmd += [str(size), str(args.ffdec.resolve())] if args.memory else [
                'LOW', str(args.ffdec.resolve()), str(size), str(SIZES[size])]
            print('Starting', size, flush=True)
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    encoding='utf-8', errors='replace', timeout=600)
            marker = 'MEMORY_RESULT ' if args.memory else 'SCALE_RESULT '
            rows = [line for line in result.stdout.splitlines() if line.startswith(marker)]
            if result.returncode or len(rows) != 1:
                raise RuntimeError(result.stdout[-4000:])
            print(json.dumps(json.loads(rows[0].split(' ', 1)[1])), flush=True)


if __name__ == '__main__':
    main()
