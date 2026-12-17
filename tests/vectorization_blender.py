"""Compare the same PBM masks through the actual bundled Potrace on Windows."""
import hashlib
import importlib.util
from pathlib import Path
import statistics
import sys
import tempfile
import time

import numpy as np

sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('trace_bench', root / '__init__.py')
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

with tempfile.TemporaryDirectory(dir=root / 'tests') as folder:
    paths = {}
    size = 2048
    for k in range(7):
        path = Path(folder) / f'{k}.pbm'
        y, x = np.ogrid[:size, :size]
        pixels = ((x + k * 7) % 103 < 40) & ((y + k * 5) % 85 < 68)
        path.write_bytes(f'P4\n{size} {size}\n'.encode() + np.packbits(pixels, axis=1).tobytes())
        paths[str(k)] = path
    for count in (1, 4, 7):
        subset = dict(list(paths.items())[:count])
        samples = {False: [], True: []}
        reference = None
        for trial in range(6):
            for parallel in (bool(trial % 2), not trial % 2):
                for path in subset.values():
                    path.with_suffix('.svg').unlink(missing_ok=True)
                start = time.perf_counter()
                addon.external_tools.complete(addon.svg_builder.vectorize(subset, parallel))
                elapsed = time.perf_counter() - start
                if trial:
                    samples[parallel].append(elapsed)
                digest = [hashlib.sha256(p.with_suffix('.svg').read_bytes()).digest() for p in subset.values()]
                if reference is None:
                    reference = digest
                assert digest == reference
        print('MASKS', count, 'median seconds', {k: round(statistics.median(v), 4) for k,v in samples.items()})
print('VECTORIZATION_PASSED')
