"""Use a local sleeping helper to exercise timeout and Windows descendant cleanup."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from time import monotonic, sleep
from unittest.mock import patch

sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('external_test', root / '__init__.py')
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
python = str(Path(sys.prefix) / 'bin' / 'python.exe')
run = addon.external_tools.run_external


def fake_steps(command, **options):
    yield from ()
    return result


def expect_error(detail, func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except RuntimeError as exc:
        assert detail in str(exc), exc
    else:
        raise AssertionError(detail)


with tempfile.TemporaryDirectory(dir=root / 'tests') as folder:
    work = Path(folder)
    missing = work / 'absent.exe'
    expect_error('Could not run Potrace', run, [str(missing)], label='Potrace', timeout=1)
    result = run([python, '-I', '-c', 'import sys;print("test");sys.exit(17)'], label='test', timeout=10)
    assert result.returncode == 17 and result.stdout.strip() == b'test'
    with patch.object(addon.svg_builder, 'external_steps', fake_steps), patch.object(addon.gfx_builder, 'external_steps', fake_steps):
        expect_error('Potrace exited with code 17', addon.svg_builder.run_potrace, work / 'a.pbm', work / 'a.svg')
    result.returncode = 0
    result.stderr = b'java.lang.RuntimeException: simulated XML failure'
    with patch.object(addon.svg_builder, 'external_steps', fake_steps), patch.object(addon.gfx_builder, 'external_steps', fake_steps):
        expect_error('simulated XML failure', addon.gfx_builder.run_ffdec, missing, '-xml2swf')
        expect_error('did not write an SVG', addon.svg_builder.run_potrace, work / 'a.pbm', work / 'a.svg')

    def stalled_trace(command, *, timeout, label):
        assert timeout == 120 and label == 'Potrace'
        return (yield from addon.external_tools.external_steps([python, '-I', '-c', 'import time; time.sleep(10)'], label=label, timeout=0.3))

    with patch.object(addon.svg_builder, 'external_steps', stalled_trace):
        expect_error('Potrace timed out', addon.svg_builder.run_potrace, work / 'a.pbm', work / 'a.svg')

    # Each helper opens a file without delete sharing. Renames after timeout
    # prove the child released its handle, even if the launcher returned first.
    for stage, seconds in [('-swf2xml', 60), ('-xml2swf', 60), ('-importShapes', 180)]:
        marker = work / stage
        child = "import sys,time; f=open(sys.argv[1],'wb'); f.write(b'ready'); f.flush(); time.sleep(15)"
        launcher = ("import subprocess,sys,time; "
                    "subprocess.Popen([sys.executable,'-I','-c',sys.argv[1],sys.argv[2]]); "
                    "time.sleep(float(sys.argv[3]))")

        def stalled_ffdec(command, *, timeout, label):
            assert timeout == seconds and command[1] == stage
            delay = '0' if stage == '-importShapes' else '15'
            return (yield from addon.external_tools.external_steps([python, '-I', '-c', launcher, child, str(marker), delay],
                       label=label, timeout=2))

        start = monotonic()
        with patch.object(addon.gfx_builder, 'external_steps', stalled_ffdec):
            expect_error(f'FFDec ({stage}) timed out', addon.gfx_builder.run_ffdec, missing, stage)
        assert marker.read_bytes() == b'ready'
        for attempt in range(20):
            try:
                marker.rename(marker.with_suffix('.closed'))
                break
            except PermissionError:
                sleep(0.05)
        else:
            raise AssertionError('child still running')
        assert monotonic() - start < 6
print('EXTERNAL_TOOLS_PASSED')
