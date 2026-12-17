"""Viewport state and measurements scoped to one minimap export."""

from contextlib import contextmanager
from itertools import chain, product
import os
from time import perf_counter

from .preferences import COLOR_TOLERANCE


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


def linear_to_srgb(c):
    if c <= 0.0031308:
        return 12.92 * c
    return 1.055 * (c ** (1.0 / 2.4)) - 0.055


def rgb8(color):
    return tuple(round(linear_to_srgb(max(0, min(1, c))) * 255) for c in color[:3])


def svg_color_to_hex(color):
    return '#%02X%02X%02X' % rgb8(color)


def closest(rgb, candidates, tolerance):
    """Compare squared sRGB distances, preserving insertion order on ties."""
    best, distance = None, float('inf')
    for key, candidate in candidates:
        delta = tuple(abs(a - b) for a, b in zip(rgb, candidate))
        if max(delta) <= tolerance:
            score = sum(d * d for d in delta)
            if score < distance:
                best, distance = key, score
    return best


def group_shades(shades, tolerance):
    """Cluster around frequent shades. Only adjacent RGB cells can contain matches."""
    buckets = {}
    groups = []
    width = tolerance + 1
    for rgb in sorted(shades, key=lambda rgb: (-len(shades[rgb]), rgb)):
        index = None
        if tolerance:
            cell = tuple(c // width for c in rgb)
            neighbors = product(*(range(c - 1, c + 2) for c in cell))
            # At most one representative per cell. Sort by original palette order for ties.
            candidates = sorted(buckets[n] for n in neighbors if n in buckets)
            index = closest(rgb, candidates, tolerance)
        if index is None:
            index = len(groups)
            if tolerance:
                buckets[cell] = (index, rgb)
            groups.append([])
        groups[index].extend(shades[rgb])
    return groups


@contextmanager
def paint_ids(scene, space, objects, groups):
    """Seven nonzero RGB bit patterns. Black objects still occlude the current batch."""
    if not groups:
        yield
        return
    shading = space.shading
    settings = [
        (shading, dict(light='FLAT', color_type='OBJECT', show_shadows=False, show_cavity=False,
                       show_xray=False, show_object_outline=False, use_dof=False)),
        (scene.display, dict(render_aa='OFF', viewport_aa='OFF')),
        (scene.view_settings, dict(view_transform='Raw', look='None', exposure=0, gamma=1,
                                   use_curve_mapping=False, use_white_balance=False)),
        (scene.render.image_settings, dict(color_depth='8', color_management='FOLLOW_SCENE')),
    ]
    saved = [(owner, {k: getattr(owner, k) for k in values}) for owner, values in settings]
    previous = {}
    try:
        for owner, values in settings:
            for key, value in values.items():
                setattr(owner, key, value)
        ids = {obj: i for i, group in enumerate(groups.values(), 1) for obj in group}
        for obj in objects:
            color = tuple(obj.color)
            code = ids.get(obj, 0)
            target = (code & 1, (code >> 1) & 1, (code >> 2) & 1, 1)
            if color != target:
                obj.color = target
                previous[obj] = color
        yield
    finally:
        try:
            for obj, color in previous.items():
                try:
                    obj.color = color
                except ReferenceError:
                    continue
        finally:
            for owner, values in saved:
                for key, value in values.items():
                    setattr(owner, key, value)


class ExportLayers:
    """Classify visible objects once. Only undo visibility changes made here."""

    def __init__(self, context, space, colors, performance, tolerance=COLOR_TOLERANCE):
        self.performance = performance
        self.colors = dict(colors)
        self.members = {key: [] for key in ('shell', 'entity', 'walls', 'custom', 'overlay')}
        base = {key: rgb8(colors[key]) for key in ('walls', 'shell', 'entity')}
        paints = {'custom': {}, 'overlay': {}}
        matches = {}
        self.batches = []
        self.order = ['shell', 'entity', 'walls']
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
                color = tuple(obj.color[:3])
                if color not in matches:
                    rgb = rgb8(color)
                    matches[color] = rgb, closest(rgb, base.items(), tolerance)
                rgb, name = matches[color]
                overlay = obj.get('_gtaminimap_draw_on_top', False)
                if overlay:
                    name = None
                if name is None:
                    name = 'overlay' if overlay else 'custom'
                    paints[name].setdefault(rgb, []).append(obj)
                self.members[name].append(obj)

            for key in self.order:
                if not self.members[key]:
                    continue
                # In the Entity pass only props get a nonzero ID. Shell is a
                # depth occluder, never a source of pixels for the prop mask.
                groups = {'entity': self.members[key]} if key == 'entity' and self.members['shell'] else {}
                self.batches.append((key, groups))
            for name, shades in paints.items():
                groups = {}
                for i, objects in enumerate(group_shades(shades, tolerance), 1):
                    key = f'{name}_{i}'
                    groups[key] = objects
                    self.colors[key] = tuple(objects[0].color)
                self.order.extend(groups)
                items = list(groups.items())
                for start in range(0, len(items), 7):
                    self.batches.append((name, dict(items[start:start + 7])))
        if performance.enabled:
            visible = len(self.other) + sum(map(len, self.members.values()))
            print(f'[Performance] Scene objects: {len(context.scene.objects)}, visible: {visible}')

    def _hide(self, objects):
        for obj in objects:
            if not obj.hide_viewport:
                obj.hide_viewport = True
                self.hidden.add(obj)
                self.performance.writes += 1

    def visible_layers(self, name):
        if name == 'entity':
            return ('entity', 'shell')
        return (name,)

    def render_objects(self, name):
        return chain.from_iterable(self.members[key] for key in self.visible_layers(name))

    def switch(self, name):
        if self.active == name:
            return
        with self.performance.measure('Visibility switching'):
            visible = set(self.visible_layers(name))
            if self.active is None:
                self._hide(self.other)
                previous = set(self.members)
            else:
                previous = set(self.visible_layers(self.active))
            for key in previous - visible:
                self._hide(self.members[key])
            for key in visible - previous:
                for obj in self.members[key]:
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
                try:
                    obj.hide_viewport = False
                    self.performance.writes += 1
                except ReferenceError:
                    continue  # Removed while a modal export was awaiting the next tick.
            self.hidden.clear()
            self.active = None
