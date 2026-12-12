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
        gfx = output / f'int{addon.operator.joaat(scene.mlo_name)}.gfx'
        gfx.write_bytes(b'previous')
        (source / '1.svg').write_bytes(b'basement')
        (source / '3.svg').write_bytes(b'ground')
        yield from launch('FLOOR')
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
        yield from launch('GFX')
        assert gfx.read_bytes().startswith(b'GFX')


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
