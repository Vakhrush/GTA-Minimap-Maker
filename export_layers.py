"""Viewport state and measurements scoped to one minimap export."""

from contextlib import contextmanager
import os
from time import perf_counter


def process_memory():
    """Return Blender's current and lifetime peak working set in MiB on Windows."""
    if os.name != 'nt':
        return None
    import ctypes as ct

    class Counters(ct.Structure):
        _fields_ = [('size', ct.c_ulong), ('faults', ct.c_ulong),
                    ('peak', ct.c_size_t), ('current', ct.c_size_t), ('rest', ct.c_size_t * 6)]

    counts = Counters()
    counts.size = ct.sizeof(counts)
    if ct.WinDLL('psapi').GetProcessMemoryInfo(ct.c_void_p(-1), ct.byref(counts), counts.size):
        return round(counts.current / 2**20), round(counts.peak / 2**20)
    return None


class ExportPerformance:
    def __init__(self, enabled):
        self.enabled = enabled
        self.started = perf_counter() if enabled else None
        self.memory_before = process_memory() if enabled else None
        self.times = {}
        self.writes = 0

    @contextmanager
    def measure(self, stage):
        if not self.enabled:
            yield
            return
        start = perf_counter()
        try:
            yield
        finally:
            self.times[stage] = self.times.get(stage, 0.0) + (perf_counter() - start)

    def report(self):
        if self.enabled:
            for stage, seconds in self.times.items():
                print(f'[Performance] {stage}: {seconds:.4f} s')
            print(f'[Performance] hide_viewport writes: {self.writes}')
            memory = process_memory()
            if memory and self.memory_before:
                print(f'[Performance] Blender memory before/after: {self.memory_before[0]}/{memory[0]} MiB')
                print(f'[Performance] Blender process peak (since launch): {memory[1]} MiB')
            print(f'[Performance] Total: {perf_counter() - self.started:.4f} s')


class ExportLayers:
    """Classify visible objects once. Only undo visibility changes made here."""

    def __init__(self, context, space, colors, performance):
        self.performance = performance
        self.colors = colors
        self.members = {key: [] for key in ('shell', 'entity', 'walls', 'custom')}
        self.other = []
        self.hidden = set()
        self.active = None
        with performance.measure('Layer preparation'):
            for obj in context.scene.objects:
                if not obj.visible_get(view_layer=context.view_layer, viewport=space):
                    continue
                if obj.type not in ('MESH', 'CURVE', 'SURFACE', 'META', 'EMPTY'):
                    self.other.append(obj)
                    continue
                r, g, b = obj.color[:3]
                for name in ('walls', 'shell', 'entity'):
                    color = colors[name]
                    if abs(r - color[0]) <= 1e-6 and abs(g - color[1]) <= 1e-6 and abs(b - color[2]) <= 1e-6:
                        self.members[name].append(obj)
                        break
                else:
                    self.members['custom'].append(obj)
        if performance.enabled:
            visible = len(self.other) + sum(map(len, self.members.values()))
            print(f'[Performance] Scene objects: {len(context.scene.objects)}, visible: {visible}')

    def _hide(self, objects):
        for obj in objects:
            if not obj.hide_viewport:
                obj.hide_viewport = True
                self.hidden.add(obj)
                self.performance.writes += 1

    def switch(self, name):
        if self.active == name:
            return
        with self.performance.measure('Visibility switching'):
            if self.active is None:
                self._hide(self.other)
                for key, objects in self.members.items():
                    if key != name:
                        self._hide(objects)
            else:
                self._hide(self.members[self.active])
                for obj in self.members[name]:
                    if obj in self.hidden:
                        obj.hide_viewport = False
                        self.hidden.remove(obj)
                        self.performance.writes += 1
            self.active = name

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        with self.performance.measure('Visibility switching'):
            for obj in self.hidden:
                obj.hide_viewport = False
                self.performance.writes += 1
            self.hidden.clear()
            self.active = None
