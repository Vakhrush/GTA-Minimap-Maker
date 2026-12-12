"""Benchmark the current checkout in a fresh Blender window."""

import ctypes as C
import hashlib
import math
from types import SimpleNamespace
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter
import traceback
import xml.etree.ElementTree as ET

import bpy


def peak_memory_mib():
    class MemoryCounters(C.Structure):
        _fields_ = [('length', C.c_ulong), ('faults', C.c_ulong)] + [
            (name, C.c_size_t) for name in ('peak', 'current', 'peak_paged', 'paged',
                                           'peak_nonpaged', 'nonpaged', 'pagefile', 'peak_pagefile')
        ]

    counters = MemoryCounters()
    counters.length = C.sizeof(counters)
    get_process = C.windll.kernel32.GetCurrentProcess
    get_process.restype = C.c_void_p
    get_info = C.windll.psapi.GetProcessMemoryInfo
    get_info.argtypes = C.c_void_p, C.POINTER(MemoryCounters), C.c_ulong
    if not get_info(get_process(), C.byref(counters), counters.length):
        raise C.WinError()
    return round(counters.peak / (1024 ** 2))


def scale_test(addon, prefs, root, count, floors):
    scene = bpy.context.scene
    op = addon.operator
    ids = list(range(-1, floors - 1)) if floors == 5 else list(range(floors))
    scene.mlo_name = 'scale_test'
    cube = scene.objects['Cube']
    colors = (prefs.shell_color, prefs.entity_color, prefs.background_color, (0.3, 0.8, 0.4, 1))
    side = math.ceil(math.sqrt(count / (4 * floors)))
    # Link the collection once so constructing the fixture doesn't dominate runtime.
    group = bpy.data.collections.new('Benchmark')
    for i in range(count):
        obj = cube if i == 0 else bpy.data.objects.new('Tile', cube.data)
        if i:
            group.objects.link(obj)
        layer, level = i % 4, (i // 4) % floors
        cell = i // (4 * floors)
        x = (cell % side + 0.6) * (1 if layer % 2 else -1)
        y = (cell // side + 0.6) * (1 if layer // 2 else -1)
        obj.location = (x, y, 5 * level)
        obj.scale = (0.51, 0.51, 0.4)
        obj.color = colors[layer]
    scene.collection.children.link(group)
    for i, entry in enumerate(addon.floor_cameras.prepare_floor_cameras(scene, ids)):
        entry.camera.location = (0, 0, 5 * i + 2)
        entry.camera.data.clip_end = 4
        entry.camera.data.ortho_scale = 2 * side + 2
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    space = area.spaces.active
    region = next(r for r in area.regions if r.type == 'WINDOW')
    space.region_3d.view_perspective = 'CAMERA'
    space.shading.light, space.shading.color_type = 'FLAT', 'OBJECT'
    bpy.context.view_layer.update()
    before = {obj: obj.hide_viewport for obj in scene.objects}
    metrics = dict(meshes=count, floors=floors, renders=0, writes=0, prepare=0., switch=0., gl=0.)
    operator = op.GTAMINIMAP_OT_make_shot
    original_render = operator.render_layer
    original_floor = operator.export_floor
    started = None

    def timed_gl(**kwargs):
        start = perf_counter()
        result = bpy.ops.render.opengl(**kwargs)
        metrics['gl'] += perf_counter() - start
        metrics['renders'] += 1
        return result

    class RenderProxy:
        ops = SimpleNamespace(render=SimpleNamespace(opengl=timed_gl))

        def __getattr__(self, name):
            return getattr(bpy, name)

    op.bpy = RenderProxy()
    if not hasattr(op, 'ExportLayers'):
        # Legacy implementation restores all non-members after each draw.
        def timed_floor(*args, **kwargs):
            nonlocal started
            started = perf_counter()
            return original_floor(*args, **kwargs)

        def timed_render(self, context, viewport, visible, members, *args):
            nonlocal started
            start = perf_counter()
            if started is not None:
                metrics['prepare'] += start - started
                started = None
            metrics['writes'] += 2 * (len(visible) - len(members))
            old_gl = metrics['gl']
            original_render(self, context, viewport, visible, members, *args)
            metrics['switch'] += perf_counter() - start - (metrics['gl'] - old_gl)

        operator.export_floor, operator.render_layer = timed_floor, timed_render
    else:
        prefs.debug_info = prefs.debug_performance = True
        original_report = op.ExportPerformance.report

        def report(self):
            metrics.update(writes=self.writes, prepare=self.times['Layer preparation'],
                           switch=self.times['Visibility switching'])
            original_report(self)

        op.ExportPerformance.report = report

    with tempfile.TemporaryDirectory(dir=root / 'tests') as folder:
        prefs.output_path = folder
        with bpy.context.temp_override(area=area, region=region):
            start = perf_counter()
            assert bpy.ops.gtaminimap.make_shot() == {'FINISHED'}
            metrics.update(total=perf_counter() - start, peak_mib=peak_memory_mib())
        assert all(obj.hide_viewport == old for obj, old in before.items())
        assert metrics['renders'] == 4 * floors
        output = Path(folder) / 'Minimap_Untitled'
        sources = output / 'Sources' / scene.mlo_name
        shapes = [2 * i + 3 for i in ids]
        svg = hashlib.sha256()
        for shape in shapes:
            data = (sources / f'{shape}.svg').read_bytes()
            assert len(ET.fromstring(data).findall('.//{*}path')) >= 5
            svg.update(data)
        xml = Path(folder) / 'check.xml'
        op.run_ffdec(Path(prefs.jpexs_path) / 'ffdec-cli.exe', '-swf2xml', next(output.glob('*.gfx')), xml)
        gfx = hashlib.sha256()
        doc = ET.parse(xml)
        for shape in shapes:
            records = doc.find(f".//item[@shapeId='{shape}']//shapeRecords")
            assert records is not None and len(records)
            gfx.update(ET.tostring(records))
        metrics.update(svg=svg.hexdigest(), gfx=gfx.hexdigest())
        print('SCALE_RESULT', json.dumps(metrics), flush=True)


def run():
    quality, ffdec, *size = sys.argv[sys.argv.index('--') + 1:]
    variant = 'current'
    sys.dont_write_bytecode = True
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location('minimap_benchmark', root / '__init__.py',
                                                  submodule_search_locations=[str(root)])
    addon = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = addon
    spec.loader.exec_module(addon)
    op = addon.operator
    entry = bpy.context.preferences.addons.new()
    entry.module = spec.name
    addon.register()
    prefs = entry.preferences
    prefs.hide_doors = prefs.auto_hide_collisions = False
    prefs.shot_quality = quality
    prefs.background_enabled, prefs.background_mode = True, 'FILL'
    prefs.jpexs_path = ffdec
    if size:
        return scale_test(addon, prefs, root, *map(int, size))
    prefs.debug_info = prefs.debug_performance = True
    prefs.debug_gfx = prefs.debug_scene = prefs.debug_camera = False
    scene = bpy.context.scene
    scene.mlo_name = 'performance_test'
    cube = scene.objects['Cube']
    cube.color = prefs.shell_color
    outside = cube.copy()
    outside.color = prefs.entity_color
    outside.location.z = -50
    scene.collection.objects.link(outside)
    # In frame and on the entity layer. Revealing this mesh adds a third SVG path.
    hidden = outside.copy()
    hidden.location = (2, 0, 0)
    hidden.scale = (0.5, 0.5, 0.5)
    hidden.hide_viewport = True
    scene.collection.objects.link(hidden)
    start = perf_counter()
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
    refresh = perf_counter() - start
    camera = scene.camera
    camera.location.z = 10
    camera.data.clip_end = 12
    camera.data.ortho_scale = 6
    area = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
    area.spaces.active.region_3d.view_perspective = 'CAMERA'
    region = next(region for region in area.regions if region.type == 'WINDOW')

    timings = {'refresh': [refresh]}

    def track(owner, name, label):
        original = getattr(owner, name)

        def timed(*args, **kwargs):
            start = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                elapsed = perf_counter() - start
                timings.setdefault(label, []).append(elapsed)
                print('BENCHMARK_STAGE', variant, quality, label, len(timings[label]), round(elapsed, 2), flush=True)

        def timed_steps(*args, **kwargs):
            start = perf_counter()
            try:
                return (yield from original(*args, **kwargs))
            finally:
                timings.setdefault(label, []).append(perf_counter() - start)

        setattr(owner, name, timed_steps if name.endswith('_steps') else timed)

    track(op.GTAMINIMAP_OT_make_shot, 'render_layer', 'render')
    track(op, '_save_potrace_ready', 'pbm')
    track(op, 'potrace_steps', 'potrace')
    track(op, 'merge_svg_layers', 'merge')
    track(op, 'gfx_steps', 'gfx')
    with tempfile.TemporaryDirectory(dir=root / 'tests', prefix='performance_') as scratch:
        prefs.output_path = scratch
        with bpy.context.temp_override(area=area, region=region):
            start = perf_counter()
            assert bpy.ops.gtaminimap.make_shot() == {'FINISHED'}
            elapsed = perf_counter() - start
        memory = peak_memory_mib()
        output = Path(scratch) / 'Minimap_Untitled'
        gfx = output / f'int{op.joaat(scene.mlo_name)}.gfx'
        assert gfx.read_bytes().startswith(b'GFX')
        first = output / 'Sources' / scene.mlo_name / '3.svg'
        root_svg = ET.parse(first).getroot()
        assert hidden.hide_viewport and not cube.hide_viewport and not outside.hide_viewport
        assert len(timings['render']) == 2 and len(timings['potrace']) == 1
        assert len(root_svg.findall('.//{*}path')) == 2
        xml_path = Path(scratch) / 'result.xml'
        op.run_ffdec(Path(prefs.jpexs_path) / 'ffdec-cli.exe', '-swf2xml', gfx, xml_path)
        xml = ET.parse(xml_path).getroot()
        backgrounds = []
        for node in xml.findall('.//item'):
            if node.get('shapeId') in ('1', '3') and node.find('shapeBounds') is not None:
                shape_bounds = node.find('shapeBounds').attrib
                records = node.find('.//shapeRecords')
                backgrounds.append((node.get('shapeId'), shape_bounds, len(list(records)) if records is not None else None))
        assert sorted(item[0] for item in backgrounds) == ['1', '3']
        assert all(item[2] for item in backgrounds)
        resolution = addon.preferences.map_resolution(prefs)
        assert list(map(float, root_svg.get('viewBox').split())) == [0, 0, resolution, resolution]
        result = dict(variant=variant, quality=quality, elapsed=round(elapsed, 2),
                      peak_mib=memory, bounds=backgrounds, view_box=root_svg.get('viewBox'),
                      timings={key: [len(values), round(sum(values), 5)] for key, values in timings.items()})
        print('BENCHMARK_RESULT', json.dumps(result), flush=True)

        # Run a second real FFDec import outside the measured interval.
        # Both interiors use shape 3 but the second has a wider footprint.
        previous = gfx.read_bytes(), first.read_bytes()
        scene.mlo_name = 'second_interior'
        other = addon.floor_cameras.prepare_floor_cameras(scene, [0])[0].camera
        other.location = camera.location
        other.data.clip_end = camera.data.clip_end
        other.data.ortho_scale = camera.data.ortho_scale
        cube.scale.x = 2
        bpy.context.view_layer.update()
        with bpy.context.temp_override(area=area, region=region):
            assert bpy.ops.gtaminimap.make_shot() == {'FINISHED'}
        assert previous == (gfx.read_bytes(), first.read_bytes())
        second = output / 'Sources' / scene.mlo_name / '3.svg'
        assert second.read_bytes() != previous[1]
        for folder in (first.parent, second.parent):
            assert {p.name for p in folder.iterdir()} == {'3.svg'}
        other_gfx = output / f'int{op.joaat(scene.mlo_name)}.gfx'
        assert set(output.iterdir()) == {gfx, other_gfx, output / 'Sources'}
        other_xml = Path(scratch) / 'second.xml'
        op.run_ffdec(Path(ffdec) / 'ffdec-cli.exe', '-swf2xml', other_gfx, other_xml)

        def records_for(document, shape):
            records = document.find(f".//item[@shapeId='{shape}']//shapeRecords")
            assert records is not None and len(records)
            return ET.tostring(records)

        other_doc = ET.parse(other_xml).getroot()
        assert records_for(xml, 1) == records_for(other_doc, 1)
        assert records_for(xml, 3) != records_for(other_doc, 3)
        print('TWO_MLO_IMPORTS_PASSED', flush=True)

        # Try to overwrite the second interior with a changed first floor and
        # an empty upper floor. The previously published files must survive.
        def snapshot():
            return {p.relative_to(output): p.read_bytes() for p in output.rglob('*') if p.is_file()}

        before = snapshot()
        cube.scale.x = 1.5
        upper = addon.floor_cameras.prepare_floor_cameras(scene, [0, 1])[1].camera
        upper.location = (100, 100, 10)
        upper.data.clip_end = 12
        upper.data.ortho_scale = 6
        bpy.context.view_layer.update()
        active_camera = scene.camera
        builds = len(timings['gfx'])
        with bpy.context.temp_override(area=area, region=region):
            try:
                bpy.ops.gtaminimap.make_shot()
            except RuntimeError as exc:
                assert 'FloorID 1: No visible geometry' in str(exc), exc
            else:
                raise AssertionError('empty upper floor did not stop publication')
        assert snapshot() == before and len(timings['gfx']) == builds
        assert scene.camera == active_camera
        print('EMPTY_UPPER_FLOOR_PASSED', flush=True)


def start():
    try:
        run()
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
    os._exit(0)


bpy.app.timers.register(start, first_interval=1.0)
