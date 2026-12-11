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
    parser.add_argument('--sizes', nargs='+', type=int, choices=SIZES, default=list(SIZES))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    # Freeze the checkout for the whole series. No dependency on Git history.
    with tempfile.TemporaryDirectory(prefix='minimap_scale_') as folder:
        snapshot = Path(folder)
        for path in [*root.glob('*.py'), root / 'potrace.exe', root / 'intEXAMPLE.gfx']:
            shutil.copyfile(path, snapshot / path.name)
        (snapshot / 'tests').mkdir()
        script = snapshot / 'tests' / 'minimap_performance_blender.py'
        shutil.copyfile(root / 'tests' / script.name, script)
        for size in args.sizes:
            cmd = [str(args.blender.resolve()), '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '1', '--python', str(script), '--', 'LOW',
                   str(args.ffdec.resolve()), str(size), str(SIZES[size])]
            print('Starting', size, flush=True)
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    encoding='utf-8', errors='replace', timeout=600)
            rows = [line for line in result.stdout.splitlines() if line.startswith('SCALE_RESULT ')]
            if result.returncode or len(rows) != 1:
                raise RuntimeError(result.stdout[-4000:])
            print(json.dumps(json.loads(rows[0].split(' ', 1)[1])), flush=True)


if __name__ == '__main__':
    main()
