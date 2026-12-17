"""Run in a fresh Blender window. Exercise real event timers and external tools."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from time import monotonic
import traceback

import bpy

sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('minimap_modal_test', root / '__init__.py')
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
entry = bpy.context.preferences.addons.new()
entry.module = spec.name
addon.register()
prefs = entry.preferences
prefs.shot_quality = 'LOW'
prefs.background_mode = 'FILL'
prefs.keep_source_svg = False
prefs.jpexs_path = ''
session = addon.export_session


def check():
    scene = bpy.context.scene
    scene.mlo_name = 'modal_test'
    window = bpy.context.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    space = area.spaces.active
    space.shading.light, space.shading.color_type = 'FLAT', 'OBJECT'
    scene.objects['Cube'].color = prefs.shell_color
    for floor in addon.floor_cameras.prepare_floor_cameras(scene, [-1, 0, 2]):
        floor.camera.location = (0, 0, 10)
        floor.camera.data.ortho_scale = 6 + floor.floor_id
        floor.camera.data.clip_end = 12
    with bpy.context.temp_override(window=window, area=area, region=region):
        assert bpy.ops.gtaminimap.view_camera(floor_id=2) == {'FINISHED'}
    assert space.region_3d.view_perspective == 'CAMERA'
    assert scene.gtaminimap_selected_floor == 2

    space.use_local_camera = True

    def snapshot():
        return (space.camera, scene.camera, scene.mlo_name, scene.render.filepath, scene.render.resolution_x,
                scene.render.resolution_y, space.overlay.show_overlays, space.show_gizmo,
                tuple((obj.name, obj.hide_viewport) for obj in scene.objects))

    def launch(target, cancel_at=None):
        before = snapshot()
        with bpy.context.temp_override(window=window, area=area, region=region):
            result = bpy.ops.gtaminimap.make_shot('INVOKE_DEFAULT', target=target, floor_id=2)
        assert result == {'RUNNING_MODAL'}, result
        start = monotonic()
        last = 0
        stages = []
        sent = False
        while session.active is not None:
            job = session.active
            assert monotonic() - start < 90, stages
            assert last <= job.fraction <= 1
            last = job.fraction
            if not stages or stages[-1] != job.stage:
                stages.append(job.stage)
                since = monotonic()
                print('MODAL_STAGE', job.title, job.stage, flush=True)
            if cancel_at and job.stage == cancel_at and not sent:
                # Let the child process start before testing cancellation.
                if cancel_at.startswith('FFDec') and monotonic() - since < 0.2:
                    yield
                    continue
                sent = True
                if cancel_at.startswith('FFDec'):
                    assert bpy.ops.gtaminimap.cancel_export() == {'FINISHED'}
                else:
                    window.event_simulate(type='ESC', value='PRESS')
                    window.event_simulate(type='ESC', value='RELEASE')
            yield
        assert snapshot() == before
        if cancel_at:
            assert cancel_at in stages, stages
        else:
            assert last >= 0.98 and any('Potrace' in stage for stage in stages), stages
        assert not list(output.glob('.minimap*'))

    with tempfile.TemporaryDirectory(dir=root / 'tests') as folder:
        prefs.output_path = folder
        output = Path(folder) / 'Minimap_Untitled'
        source = output / 'Sources' / scene.mlo_name
        source.mkdir(parents=True)
        gfx = output / f'int{addon.gfx_builder.joaat(scene.mlo_name)}.gfx'
        gfx.write_bytes(b'previous')
        (source / '1.svg').write_bytes(b'basement')
        (source / '3.svg').write_bytes(b'ground')
        import base64
        import re
        from unittest.mock import patch
        # Preview must ignore export paths and must not require FFDec.
        prefs.output_path = str(Path(folder) / 'missing')
        with patch.object(addon.preview.webbrowser, 'open_new_tab', return_value=True) as opened:
            yield from launch('PREVIEW')
            page = Path(bpy.app.tempdir) / 'gtaminimap-preview.html'
            opened.assert_called_once_with(page.as_uri())
            data = re.search('base64,([^"]+)', page.read_text(encoding='utf-8'))
            preview_svg = base64.b64decode(data[1])
        assert not (source / '7.svg').exists() and gfx.read_bytes() == b'previous'
        prefs.output_path = folder
        yield from launch('FLOOR')
        assert preview_svg == (source / '7.svg').read_bytes()
        print('PREVIEW_PASSED', flush=True)
        assert (source / '7.svg').read_bytes().startswith(b'<?xml')
        assert (source / '1.svg').read_bytes() == b'basement'
        assert (source / '3.svg').read_bytes() == b'ground'
        assert gfx.read_bytes() == b'previous'
        yield from launch('SVG')
        assert all((source / name).read_bytes().startswith(b'<?xml') for name in ('1.svg','3.svg','7.svg'))
        assert gfx.read_bytes() == b'previous'
        saved = {p: p.read_bytes() for p in source.iterdir()}
        prefs.jpexs_path = sys.argv[-1]
        yield from launch('GFX', 'Shell: PNG to PBM')
        yield from launch('GFX', 'FFDec: XML to SWF')
        assert {p: p.read_bytes() for p in source.iterdir()} == saved
        assert gfx.read_bytes() == b'previous'
        prefs.keep_source_svg = True
        with patch.object(addon.gfx_builder, 'ffdec_steps', wraps=addon.gfx_builder.ffdec_steps) as commands:
            yield from launch('GFX')
            stages = [call.args[1] for call in commands.call_args_list]
            expected = ['-xml2swf', '-importShapes']
            if not addon.gfx_builder.bundled_xml(root / 'intEXAMPLE.gfx', Path(prefs.jpexs_path) / 'ffdec-cli.exe'):
                expected.insert(0, '-swf2xml')
            assert stages == expected, stages
            print('TEMPLATE_PASSED', stages, flush=True)
        assert gfx.read_bytes().startswith(b'GFX')

        # Both surfaces have the same origin. Their visible order changes across X.
        import xml.etree.ElementTree as ET
        cube = scene.objects['Cube']
        paint = []
        for tilt, color in ((0.35, (1, 0, 0, 1)), (-0.35, (0, 0, 1, 1)), (0, prefs.shell_color)):
            obj = cube.copy()
            scene.collection.objects.link(obj)
            obj.scale = (1, 1, 0.05)
            obj.rotation_euler.y = tilt
            obj.color = color
            paint.append(obj)
        paint[-1]['_gtaminimap_draw_on_top'] = True
        paint[-1].location.x = 2
        paint[-1].scale.x = 0.2
        colors = [tuple(obj.color) for obj in paint]
        prefs.background_mode = 'SHELL'
        before = (scene.display.render_aa, scene.view_settings.view_transform, space.shading.show_object_outline)
        trace = addon.svg_builder.potrace_steps
        masks = {}

        def capture(path, svg):
            if path.stem == 'entity' or path.stem.startswith(('custom_', 'overlay_')):
                _, dims, data = path.read_bytes().split(b'\n', 2)
                width, height = map(int, dims.split())
                def pixel(x):
                    return bool(data[(height // 2) * ((width + 7) // 8) + x // 8] & (128 >> (x % 8)))
                samples = (6, 8, 9, 4, 11) if path.stem == 'entity' else (7, 9, 12)
                masks[path.stem] = tuple(pixel(width * n // 16) for n in samples)
            return (yield from trace(path, svg))

        with patch.object(addon.svg_builder, 'potrace_steps', capture):
            yield from launch('FLOOR')
        assert masks == {'custom_1': (False, True, False), 'custom_2': (True, False, False),
                         'overlay_1': (False, False, True)}, masks
        groups = ET.parse(source / '7.svg').getroot().findall('{*}g')
        fills = [g.get('fill') for g in groups]
        shell = addon.export_layers.svg_color_to_hex(prefs.shell_color)
        assert fills == [shell, addon.export_layers.svg_color_to_hex(prefs.background_color), '#0000FF', '#FF0000', shell], fills
        assert colors == [tuple(obj.color) for obj in paint]
        assert before == (scene.display.render_aa, scene.view_settings.view_transform, space.shading.show_object_outline)
        # Exercise non-default tracing and verify that both colors survive JPEXS.
        prefs.potrace_turnpolicy = 'left'
        prefs.potrace_opticurve = False
        yield from launch('GFX')
        xml_path = Path(folder) / 'paint.xml'
        addon.gfx_builder.run_ffdec(Path(prefs.jpexs_path) / 'ffdec-cli.exe', '-swf2xml', gfx, xml_path)
        shape = ET.parse(xml_path).find(".//item[@shapeId='7']")
        rgb = {(el.get('red'), el.get('green'), el.get('blue')) for el in shape.iter() if 'red' in el.attrib}
        assert {('255', '0', '0'), ('0', '0', '255')} <= rgb, rgb
        # Eight distinct swatches force a second ID pass. A ninth color
        # behind the first swatch must remain fully covered in that pass.
        swatches = []
        for i in range(9):
            obj = cube.copy()
            scene.collection.objects.link(obj)
            obj.scale = (0.15, 0.15, 0.05)
            obj.location = ((i % 8 - 3.5) * 0.6, 2, -0.5 if i == 8 else 0.5)
            obj.color = (0.04 + i * 0.09, 0.65, 0.2, 1)
            swatches.append(obj)
        yield from launch('FLOOR')
        fills = {g.get('fill') for g in ET.parse(source / '7.svg').getroot().findall('{*}g')}
        shades = [addon.export_layers.svg_color_to_hex(obj.color) for obj in swatches]
        assert set(shades[:8]) <= fills and shades[-1] not in fills, (shades, fills)
        parallel_svg = (source / '7.svg').read_bytes()
        prefs.parallel_vectorization = False
        yield from launch('FLOOR')
        assert parallel_svg == (source / '7.svg').read_bytes()
        prefs.parallel_vectorization = True
        paint.extend(swatches)
        print('PAINT_DEPTH_PASSED', flush=True)

        # Two slabs with a gap. Clip End includes the lower cabinet throughout.
        for obj in paint:
            bpy.data.objects.remove(obj, do_unlink=True)
        cube.scale = (0.75, 1, 0.05)
        cube.location.x = -1
        slab = cube.copy()
        slab.location.x = 1
        scene.collection.objects.link(slab)
        cabinet = cube.copy()
        cabinet.scale = (0.25, 0.5, 0.2)
        cabinet.location = (-1, 0, -0.6)
        cabinet.color = prefs.entity_color
        scene.collection.objects.link(cabinet)
        space.shading.show_xray = True
        prefs.background_enabled = False
        entity = addon.export_layers.svg_color_to_hex(prefs.entity_color)
        def floor_fills():
            return [g.get('fill') for g in ET.parse(source / '7.svg').getroot().findall('{*}g')]

        yield from launch('FLOOR')
        assert floor_fills() == [shell], floor_fills()
        # A wide lower cabinet is visible only through the gap. The inclined
        # prop emerges from the right slab, so only its high end survives.
        cabinet.scale.x = 0.85
        cabinet.location.x = -0.5
        slope = cabinet.copy()
        slope.location = (1, 0, 0)
        slope.scale = (0.7, 0.5, 0.04)
        slope.rotation_euler.y = -0.5
        scene.collection.objects.link(slope)
        props = (cube, slab, cabinet, slope)
        colors = [tuple(obj.color) for obj in props]
        masks.clear()
        with patch.object(addon.svg_builder, 'potrace_steps', capture):
            yield from launch('FLOOR')
        assert masks['entity'] == (False, True, False, False, True), masks
        assert floor_fills() == [shell, entity], floor_fills()
        assert space.shading.show_xray and colors == [tuple(obj.color) for obj in props]
        # Hidden Shell must not occlude the cabinet.
        cube.hide_viewport = slab.hide_viewport = True
        yield from launch('FLOOR')
        assert floor_fills() == [entity], floor_fills()
        print('SHELL_OCCLUSION_PASSED', flush=True)
        with bpy.context.temp_override(window=window, area=area, region=region):
            assert addon.export_pipeline.workload_warning(bpy.context, 'FLOOR') is None
            prefs.shot_quality = 'ULTRA'
            assert addon.export_pipeline.workload_warning(bpy.context, 'FLOOR')
            assert bpy.ops.gtaminimap.make_shot('INVOKE_DEFAULT', target='FLOOR', floor_id=2) == {'RUNNING_MODAL'}
        for _ in range(5):
            yield
        assert session.active is None
        window.event_simulate(type='ESC', value='PRESS')
        window.event_simulate(type='ESC', value='RELEASE')
        for _ in range(5):
            yield
        assert session.active is None
        # Suppression skips even the layer estimate. Cancel before the 8K render.
        with bpy.context.temp_override(window=window, area=area, region=region):
            prefs.show_workload_warning = False
            with patch.object(addon.export_pipeline, 'ExportLayers', side_effect=AssertionError('unexpected estimate')):
                for target in ('PREVIEW', 'FLOOR', 'SVG', 'GFX'):
                    assert addon.export_pipeline.workload_warning(bpy.context, target) is None
            assert bpy.ops.gtaminimap.make_shot('INVOKE_DEFAULT', target='FLOOR', floor_id=2) == {'RUNNING_MODAL'}
            assert session.active is not None
            assert bpy.ops.gtaminimap.cancel_export() == {'FINISHED'}
            prefs.show_workload_warning = True
            assert addon.export_pipeline.workload_warning(bpy.context, 'FLOOR')
        for _ in range(100):
            if session.active is None:
                break
            yield
        assert session.active is None
        # Confirm the same popup at low resolution and check it starts the
        # cancellable modal operator, rather than a blocking execute call.
        prefs.shot_quality = 'LOW'
        with bpy.context.temp_override(window=window, area=area, region=region):
            with patch.object(addon.operator, 'workload_warning', return_value=('Slow test',)):
                assert bpy.ops.gtaminimap.make_shot('INVOKE_DEFAULT', target='FLOOR', floor_id=2) == {'RUNNING_MODAL'}
        for _ in range(5):
            yield
        window.event_simulate(type='RET', value='PRESS')
        window.event_simulate(type='RET', value='RELEASE')
        for _ in range(100):
            if session.active is not None:
                break
            yield
        assert session.active is not None, 'Confirmation did not start a modal job'
        assert bpy.ops.gtaminimap.cancel_export() == {'FINISHED'}
        for _ in range(100):
            if session.active is None:
                break
            yield
        assert session.active is None
        print('HEAVY_WARNING_PASSED', flush=True)


steps = check()


def tick():
    try:
        next(steps)
        return 0.01
    except StopIteration:
        print('MODAL_EXPORT_PASSED', flush=True)
        os._exit(0)
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=1.0)
