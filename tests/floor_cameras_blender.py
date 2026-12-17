"""Run with blender --background --factory-startup --python-exit-code 1 --python <this file>."""

import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import bpy


sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('minimap_floor_camera_test', root / '__init__.py',
                                             submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
prefs_entry = bpy.context.preferences.addons.new()
prefs_entry.module = spec.name
addon.register()
prefs_entry.preferences.hide_doors = prefs_entry.preferences.auto_hide_collisions = False


class Layout:
    def __init__(self, items, expanded):
        self.items = items
        self.expanded = expanded

    def panel(self, name, *, default_closed):
        self.items.append(('panel', name, default_closed))
        return self, self if self.expanded else None

    def row(self, **kwargs):
        return self

    box = row

    def prop(self, owner, name, **kwargs):
        self.items.append(('property', name))

    def label(self, *, text):
        self.items.append(('label', text))

    def separator(self):
        pass

    def operator(self, name, **kwargs):
        self.items.append(('operator', name))
        return SimpleNamespace()

    def menu(self, name, *, text):
        self.items.append(('menu', text))


def draw_panel(expanded=False):
    items = []
    addon.panel.GTAMINIMAP_PT_panel.draw(SimpleNamespace(layout=Layout(items, expanded)), bpy.context)
    return items


def assert_range(camera, expected):
    actual = addon.camera_geometry.camera_vertical_range(camera)
    assert all(abs(a - b) < 1e-5 for a, b in zip(actual, expected)), (actual, expected)


assert 'panel' in bpy.types.UILayout.bl_rna.functions
scene = bpy.context.scene
scene.mlo_name = 'test_interior'
old_camera = scene.camera
legacy_data = bpy.data.cameras.new('MinimapCam_1floor')
legacy_data.type = 'ORTHO'
legacy_camera = bpy.data.objects.new('MinimapCam_1floor', legacy_data)
scene.collection.objects.link(legacy_camera)
assert not any(item[:2] == ('panel', 'gtaminimap_floor_cameras') for item in draw_panel())
assert addon.floor_cameras.active_floor_cameras(scene)[0][1] == legacy_camera
assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
assert ('panel', 'gtaminimap_floor_cameras', False) in draw_panel()
assert ('property', 'mode') not in draw_panel()
assert ('property', 'mode') in draw_panel(True)
assert ('property', 'lower_z') not in draw_panel(True)

floor = addon.floor_cameras.floor_entries(scene)[0]
camera = floor.camera
assert camera == legacy_camera
assert bpy.ops.gtaminimap.exit_minimap_mode() == {'FINISHED'}
assert scene.camera == old_camera and ('label', 'Floor Cameras') in draw_panel()

floor.mode = 'MANUAL_Z'
floor.lower_z, floor.upper_z = 1.25, 4.5
floor.mode = 'AUTO'
floor.mode = 'MANUAL_Z'
assert (floor.lower_z, floor.upper_z) == (1.25, 4.5)
assert ('property', 'lower_z') in draw_panel(True) and ('property', 'upper_z') in draw_panel(True)
assert bpy.ops.gtaminimap.apply_floor_range(floor_id=0) == {'FINISHED'}
assert_range(camera, (1.25, 4.5))
assert scene.camera == old_camera
camera.name = 'Renamed floor camera'
assert addon.floor_cameras.active_floor_cameras(scene)[0][1] == camera
assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
assert scene.camera == camera
assert_range(camera, (1.25, 4.5))
assert bpy.ops.gtaminimap.exit_minimap_mode() == {'FINISHED'}

before = tuple(camera.location), camera.data.clip_start, camera.data.clip_end
floor.lower_z = 9
assert bpy.ops.gtaminimap.apply_floor_range(floor_id=0) == {'CANCELLED'}
assert (tuple(camera.location), camera.data.clip_start, camera.data.clip_end) == before
floor.lower_z = 1.25
try:
    addon.floor_geometry.apply_floor_range(bpy.context, camera, -3, 0, height_offset=110)
except ValueError:
    pass
else:
    raise AssertionError('Expected automatic clipping to fail after attempting to move the camera')
assert (tuple(camera.location), camera.data.clip_start, camera.data.clip_end) == before

scene.mlo_name = 'second_interior'
assert not any(item[:2] == ('panel', 'gtaminimap_floor_cameras') for item in draw_panel())
assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
other = scene.camera
assert other != camera
assert bpy.ops.gtaminimap.exit_minimap_mode() == {'FINISHED'}
scene.mlo_name = 'test_interior'
scene.mlo_name = ''
assert addon.floor_cameras.active_floor_cameras(scene)[0][1] == camera
scene.mlo_name = 'test_interior'

with tempfile.TemporaryDirectory(dir=root / 'tests') as work_dir:
    filepath = str(Path(work_dir) / 'floor_cameras.blend')
    original = (scene.camera.name, scene.render.resolution_x, tuple(scene.objects['Cube'].color))
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
    cube = scene.objects['Cube']
    prefs_entry.preferences.custom_paint_color = (0.5, 0.25, 0.125, 1)
    prefs_entry.preferences.draw_on_top = True
    with bpy.context.temp_override(selected_objects=[cube]):
        assert bpy.ops.gtaminimap.apply_color_selected() == {'FINISHED'}
    preview = addon.scene_state.active_preview(scene)
    with preview.track_visibility(bpy.context.view_layer):
        cube.hide_set(True)
    # A failed save must resume the same preview as a successful one.
    addon.scene_state._before_save(None)
    assert not cube.hide_get() and tuple(cube.color) == original[2]
    assert addon.scene_state._after_save in bpy.app.handlers.save_post_fail
    addon.scene_state._after_save(None)
    assert cube.hide_get() and scene.camera == camera
    bpy.ops.wm.save_as_mainfile(filepath=filepath)
    assert scene.camera == camera and cube.hide_get() and tuple(cube.color) == (0.5, 0.25, 0.125, 1)
    bpy.ops.wm.open_mainfile(filepath=filepath)
    scene = bpy.context.scene
    cube = scene.objects['Cube']
    assert (scene.camera.name, scene.render.resolution_x, tuple(cube.color)) == original
    assert not cube.hide_get() and cube['_gtaminimap_draw_on_top']
    assert addon.scene_state.active_preview(scene) is None
    floor = addon.floor_cameras.floor_entries(scene)[0]
    assert floor.mode == 'MANUAL_Z' and (floor.lower_z, floor.upper_z) == (1.25, 4.5)
    assert floor.camera.name == 'Renamed floor camera'
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
    assert tuple(cube.color) == (0.5, 0.25, 0.125, 1)
    assert bpy.ops.gtaminimap.exit_minimap_mode() == {'FINISHED'}
    assert_range(floor.camera, (1.25, 4.5))
    assert ('label', 'Floor Cameras') in draw_panel()
    bpy.data.objects.remove(floor.camera, do_unlink=True)
    assert not any(item[:2] == ('panel', 'gtaminimap_floor_cameras') for item in draw_panel())
    assert addon.floor_cameras.active_floor_cameras(scene) == []
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
    floor = addon.floor_cameras.floor_entries(scene)[0]
    assert floor.mode == 'MANUAL_Z'
    assert_range(floor.camera, (1.25, 4.5))
    assert ('label', 'Floor Cameras') in draw_panel()
    assert bpy.ops.gtaminimap.exit_minimap_mode() == {'FINISHED'}

print('FLOOR_CAMERAS_PASSED: panel lifecycle, manual range, rollback, camera rename, MLO scope, save/reload and deletion')
