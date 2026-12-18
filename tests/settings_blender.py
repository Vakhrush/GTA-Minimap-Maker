"""Run like visibility_blender.py; regression tests for preferences and visibility."""

from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import patch
import sys
import tempfile

import bpy

state = runpy.run_path(str(Path(__file__).with_name('visibility_blender.py')))
addon = state['addon']
entry = bpy.context.preferences.addons.new()
entry.module = addon.__name__
addon.register()
prefs = entry.preferences
settings = addon.preferences
visibility = sys.modules[addon.__name__ + '.scene_visibility']
floor_geometry = sys.modules[addon.__name__ + '.floor_geometry']
camera_geometry = sys.modules[addon.__name__ + '.camera_geometry']


def reset_preferences():
    for key in settings.GTAMINIMAP_Preferences.__annotations__:
        prefs.property_unset(key)


for fill, shell, expected in [(True, False, (True, False)), (False, True, (False, True)), (False, False, (False, False))]:
    reset_preferences()
    prefs.show_background, prefs.auto_walls_from_shell = fill, shell
    settings.migrate_preferences(prefs)
    assert settings.background_options(prefs) == expected
    assert (prefs.show_background, prefs.auto_walls_from_shell) == (fill, shell)
reset_preferences()
prefs.show_background = prefs.auto_walls_from_shell = True
settings.migrate_preferences(prefs)
assert settings.background_options(prefs) == (False, True)
prefs.background_mode = 'SHELL'
prefs.background_enabled = False
assert settings.background_options(prefs) == (False, False)
prefs.background_enabled = True
prefs.background_mode = 'FILL'
assert settings.background_options(prefs) == (True, False)

reset_preferences()
settings.migrate_preferences(prefs)
assert settings.background_options(prefs) == (False, True)
assert prefs.keep_source_svg
assert prefs.square_corners
prefs.square_corners = False
settings.migrate_preferences(prefs)
assert not prefs.square_corners
prefs.property_unset('square_corners')
assert prefs.square_corners
reset_preferences()
prefs.shot_resolution = 3072
settings.migrate_preferences(prefs)
assert prefs.manual_quality and settings.map_resolution(prefs) == 3072
prefs.shot_quality = 'ULTRA'
assert settings.map_resolution(prefs) == 3072
prefs.manual_quality = False
assert prefs.shot_resolution == 8192 and settings.map_resolution(prefs) == 8192
for preset, value in settings.QUALITY_RESOLUTIONS.items():
    prefs.shot_quality = preset
    assert prefs.shot_resolution == value and settings.map_resolution(prefs) == value

# Draw the real UI functions into a recording layout to verify control placement
# and enabled states without writing UI state or relying on a foreground window.
class Layout:
    def __init__(self, records, enabled=True):
        self.records, self.enabled = records, enabled
    def row(self, **kwargs):
        return Layout(self.records, self.enabled)
    box = column = row
    def prop(self, owner, name, **kwargs):
        self.records.append(('prop', name, self.enabled, kwargs))
    def label(self, **kwargs):
        pass
    def separator(self):
        pass
    def panel(self, *_args, **_kwargs):
        return self, None
    def operator(self, name, **kwargs):
        self.records.append(('operator', name, self.enabled, kwargs))
        return SimpleNamespace()


class PreferenceView:
    def __init__(self, layout):
        self.layout = layout
    def __getattr__(self, name):
        return getattr(prefs, name)


records = []
prefs.manual_quality = False
prefs.background_mode = 'FILL'
prefs.tab = 'GENERAL'
settings.GTAMINIMAP_Preferences.draw(PreferenceView(Layout(records)), bpy.context)
assert next(item for item in records if item[1] == 'shot_resolution')[2] is False
assert next(item for item in records if item[1] == 'wall_thickness')[2] is False
assert any(item[1] == 'background_enabled' for item in records)
assert not any(item[1] == 'custom_paint_color' for item in records)
for tab in ('THANKS', 'COLORS', 'ADVANCED'):
    prefs.tab = tab
    settings.GTAMINIMAP_Preferences.draw(PreferenceView(Layout(records)), bpy.context)
assert not prefs.hide_export_settings
assert any(item[1] == 'hide_export_settings' for item in records)
assert any(item[1] == 'camera_height_offset' for item in records)
names = [item[1] for item in records]
assert names.index('background_color') < names.index('custom_paint_color') < names.index('color_tolerance')
assert names.index('keep_source_svg') + 1 == names.index('debug_info')
assert 'color_tolerance' in names and prefs.color_tolerance == 3
assert 'potrace_alphamax' not in names
prefs.tab = 'POTRACE'
records.clear()
settings.GTAMINIMAP_Preferences.draw(PreferenceView(Layout(records)), bpy.context)
assert all(any(r[1] == key for r in records) for key in settings.POTRACE_FIELDS)
assert not any(r[1] == 'color_tolerance' for r in records)
prefs.tab = 'GENERAL'
defaults = ['--alphamax', '1.0', '--opttolerance', '2.0', '--turdsize', '20']
assert settings.potrace_options(prefs) == defaults
prefs.potrace_turdsize = 9
prefs.potrace_turnpolicy = 'left'
prefs.potrace_opticurve = False
prefs.potrace_alphamax = 0.8
assert settings.potrace_options(prefs) == ['--alphamax', '0.8', '--opttolerance', '2.0', '--turdsize', '9',
                                          '--longcurve', '--turnpolicy', 'left']
assert bpy.ops.gtaminimap.reset_potrace() == {'FINISHED'}
assert settings.potrace_options(prefs) == defaults
prefs.entity_color = prefs.shell_color = prefs.background_color = (0, 0, 0, 1)
assert bpy.ops.gtaminimap.reset_colors() == {'FINISHED'}
assert all(not prefs.is_property_set(k) for k in ('entity_color', 'shell_color', 'background_color'))
assert prefs.show_workload_warning and 'show_workload_warning' in names
records.clear()
addon.operator.GTAMINIMAP_OT_make_shot.draw(SimpleNamespace(layout=Layout(records), _warning=('Busy',)), bpy.context)
control = next(item for item in records if item[1] == 'show_workload_warning')
assert control[3]['invert_checkbox'] and control[3]['text'] == "Don't show this again"
assert not prefs.debug_performance
prefs.debug_performance = True
assert not addon.diagnostics.debug_enabled('performance')
prefs.debug_info = True
assert addon.diagnostics.debug_enabled('performance')
prefs.tab = 'ADVANCED'
records.clear()
settings.GTAMINIMAP_Preferences.draw(PreferenceView(Layout(records)), bpy.context)
assert any(item[1] == 'debug_performance' for item in records)
prefs.debug_info = prefs.debug_performance = False
records.clear()
addon.panel.GTAMINIMAP_PT_panel.draw(SimpleNamespace(layout=Layout(records)), bpy.context)
assert not any(item[1] in ('shot_quality', 'wall_thickness', 'auto_walls_from_shell') for item in records)
button = next(item for item in records if item[1] == 'gtaminimap.make_shot')
assert button[3] == {'text': 'Create GFX', 'icon': 'EXPORT'}
current_name = bpy.context.scene.mlo_name
bpy.context.scene.mlo_name = ' '
records.clear()
addon.panel.GTAMINIMAP_PT_panel.draw(SimpleNamespace(layout=Layout(records)), bpy.context)
assert [item[3]['text'] for item in records if item[1] == 'gtaminimap.make_shot'] == ['Create GFX', 'Export SVG Only']
bpy.context.scene.mlo_name = current_name

# Non-default margins preserve the same formulas.
scene = bpy.context.scene
camera = state['camera']
scene.camera = camera
scene.mlo_name = 'fit_mlo'
scene.objects['fit_mlo'].hide_set(False)
scene.objects['fit_child'].hide_set(False)
camera.location = (0, 0, 3)
bpy.context.view_layer.update()
floor_geometry.set_camera_clipping(camera, 0, 4, lambda _: None, margin=5)
assert abs(camera.data.clip_end - 3.2) < 1e-5
camera_geometry.fit_camera(bpy.context, camera, lambda _: None, margin=10)
assert abs(camera.data.ortho_scale - 132) < 1e-4
_, messages = floor_geometry.choose_floor_bounds({0: [(0, 0, 0, 100)], 1: [(4, 4, 4, 100)]},
                                                 lambda _: None, camera_height_offset=25)
assert any('camera Z=7.0000' in message for message in messages)

# Real Sollumz portal assignments use portal IDs, not their indices or Room IDs.
ytyp = scene.ytyps[0]
mlo = ytyp.new_archetype()
mlo.type, mlo.name = 'sollumz_archetype_mlo', 'door_test_mlo'
scene.mlo_name = mlo.name
room = mlo.new_room()
portal = mlo.new_portal()
portal.id = 42
type(mlo).update_cached_portal_enum_items(mlo.uuid)


def object_with_child(name):
    root = bpy.data.objects.new(name, None)
    child = bpy.data.objects.new(name + '_mesh', bpy.data.meshes.new(name))
    scene.collection.objects.link(root)
    scene.collection.objects.link(child)
    child.parent = root
    return root, child


door, door_mesh = object_with_child('portal_door')
unrelated, unrelated_mesh = object_with_child('room_only_door')
entity = mlo.new_entity()
entity.linked_object = door
entity.attached_portal_id = '42'
entity.flags.total = '0'
room_entity = mlo.new_entity()
room_entity.linked_object = unrelated
room_entity.attached_room_id = str(room.id)
assert room_entity.attached_portal_id == '-1'

static_doorway = object_with_child('static_portal_prop')
static_entity = mlo.new_entity()
static_entity.linked_object = static_doorway[0]
static_entity.attached_portal_id = '42'
static_entity.flags.total = '32'
assert static_entity.flags.flag6

# Props may have their archetypes in a separate YTYP. The entity's reference
# identifies the archetype even when the Blender object's name is unrelated.
props = scene.ytyps.add()
props.name = 'door_test_mlo_props'
ytyp = scene.ytyps[0]
mlo = next(archetype for archetype in ytyp.archetypes if archetype.name == scene.mlo_name)
doors_from_ytyp = []
for kind in ('NORMAL', 'GARAGE', 'SLIDING'):
    definition = props.new_archetype()
    definition.name = f'example_{kind.lower()}'
    definition.special_attribute = f'IS_{kind}_DOOR'
    instance = object_with_child(f'piece_{kind.lower()}_instance')
    doors_from_ytyp.extend(instance)
    placed = mlo.new_entity()
    placed.archetype_name = definition.name.upper()
    placed.linked_object = instance[0]
    placed.flags.total = '32'
    assert placed.get('attached_portal_id', -1) == -1

other_mlo = ytyp.new_archetype()
other_mlo.type, other_mlo.name = 'sollumz_archetype_mlo', 'other_door_test_mlo'
other_objects = object_with_child('other_mlo_example')
other_entity = other_mlo.new_entity()
other_entity.archetype_name = 'example_normal'
other_entity.linked_object = other_objects[0]

bpy.context.view_layer.update()
mlo = next(archetype for archetype in ytyp.archetypes if archetype.name == scene.mlo_name)
entity = next(candidate for candidate in mlo.entities if candidate.linked_object == door)
portal = mlo.portals[0]
assert entity.get('attached_portal_id') == 42
saved = ({k: v.to_dict() if hasattr(v, 'to_dict') else v for k, v in entity.items()}, mlo.id, mlo.uuid, portal.id)
# Simulate the bad owner/cache state without reading the dynamic enum at all.
with patch.object(type(entity), 'get_mlo_archetype', side_effect=AssertionError('Must not resolve/mutate YTYP')):
    assert not visibility.hide_mlo_doors(bpy.context, lambda _: None)
assert saved == ({k: v.to_dict() if hasattr(v, 'to_dict') else v for k, v in entity.items()}, mlo.id, mlo.uuid, portal.id), (saved, ({k: v.to_dict() if hasattr(v, 'to_dict') else v for k, v in entity.items()}, mlo.id, mlo.uuid, portal.id))
assert door.hide_get() and door_mesh.hide_get()
assert not unrelated.hide_get() and not unrelated_mesh.hide_get()
assert all(obj.hide_get() for obj in doors_from_ytyp)
assert not any(obj.hide_get() for obj in (*static_doorway, *other_objects))
# Layer render hide_viewport toggles must not reveal the locally hidden door.
door_mesh.hide_viewport = True
door_mesh.hide_viewport = False
assert door_mesh.hide_get() and not door_mesh.visible_get()
portal.id = 43
type(mlo).update_cached_portal_enum_items(mlo.uuid)
door.hide_set(False)
door_mesh.hide_set(False)
visibility.hide_mlo_doors(bpy.context, lambda _: None)
assert not door.hide_get() and not door_mesh.hide_get()
assert all(obj.hide_get() for obj in doors_from_ytyp)

# Exercise the actual Refresh/Exit path, including objects that were already hidden.
portal.id = 42
type(mlo).update_cached_portal_enum_items(mlo.uuid)
for obj in doors_from_ytyp:
    obj.hide_set(False)
doors_from_ytyp[0].hide_set(True)
prefs.hide_doors, prefs.auto_hide_collisions = True, False
assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
assert all(obj.hide_get() for obj in [door, door_mesh, *doors_from_ytyp])
assert not any(obj.hide_get() for obj in (*static_doorway, *other_objects))
assert bpy.ops.gtaminimap.exit_minimap_mode() == {'FINISHED'}
assert doors_from_ytyp[0].hide_get()
assert not any(obj.hide_get() for obj in [door, door_mesh, *doors_from_ytyp[1:]])

collision, _ = object_with_child('collision_test')
collision.sollum_type = 'sollumz_bound_composite'
assert visibility.hide_collisions(lambda _: None) is None
assert collision.hide_get() and not scene.sollumz_show_collisions
with patch.object(visibility, 'bpy', SimpleNamespace(ops=SimpleNamespace(
        sollumz=SimpleNamespace(hide_collisions=SimpleNamespace(poll=lambda: False))))):
    assert 'unavailable' in visibility.hide_collisions(lambda _: None)

# The final two Refresh actions must be doors then collisions; disabled options
# must not call either action. Other setup failures must not prevent completion.
calls = []
prefs.hide_doors = prefs.auto_hide_collisions = True
with patch.object(addon.operator, 'hide_mlo_doors', lambda *args: calls.append('doors') or []), \
     patch.object(addon.operator, 'hide_collisions', lambda *args: calls.append('collisions')):
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
    assert calls == ['doors', 'collisions']
    calls.clear()
    prefs.hide_doors = prefs.auto_hide_collisions = False
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
    assert not calls

prefs.auto_hide_collisions = True
with patch.object(addon.operator, 'hide_collisions', lambda *args: 'Test: collision operator unavailable.'):
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
prefs.auto_hide_collisions = False

# Exercise the existing layered export with a tiny substitute for OpenGL and
# Potrace. Real mask/recolor/merge code runs; external GFX tools are not launched.
scene.mlo_name = 'fit_mlo'
scene.camera = camera
camera.rotation_euler = (0, 0, 0)
camera.name = 'MinimapCam_export_test'
area = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
space = area.spaces.active
space.region_3d.view_perspective = 'CAMERA'
region = next(region for region in area.regions if region.type == 'WINDOW')
settings.migrate_preferences(prefs)
prefs.debug_info = False
export_colors = {obj: tuple(obj.color) for obj in scene.objects
                 if obj.type in ('MESH', 'CURVE', 'SURFACE', 'META', 'EMPTY')}
for obj in export_colors:
    obj.color = prefs.shell_color
next(obj for obj in export_colors if obj.type == 'MESH').color = prefs.entity_color
for enabled, mode in [(False, 'FILL'), (True, 'FILL'), (True, 'SHELL')]:
    prefs.background_enabled, prefs.background_mode = enabled, mode
    rendered, traced, shell_calls = [], [], []
    def fake_render(**kwargs):
        path = Path(scene.render.filepath)
        rendered.append(path.name)
        image = bpy.data.images.new('tiny_render', width=2, height=2, alpha=True)
        image.pixels[:] = [0.5, 0.5, 0.5, float(path.stem != 'entity')] * 4
        image.filepath_raw, image.file_format = str(path), 'PNG'
        image.save()
        bpy.data.images.remove(image)
        return {'FINISHED'}
    def fake_trace(pbm, svg):
        yield from ()
        traced.append(svg.name)
        svg.write_text('<svg viewBox="0 0 2 2"><g fill="#000000"><path d="M0 0L2 0L2 2Z"/></g></svg>')
        return True
    class RenderBpy:
        ops = SimpleNamespace(render=SimpleNamespace(opengl=fake_render))
        def __getattr__(self, name):
            return getattr(bpy, name)
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='export_test_') as folder:
        target = Path(folder)
        assert target.resolve().parent == Path(__file__).resolve().parent
        with patch.object(addon.export_pipeline, 'bpy', RenderBpy()), \
             patch.object(addon.svg_builder, 'potrace_steps', fake_trace), \
             patch.object(addon.svg_builder, 'add_shell_walls', lambda *args: shell_calls.append(args)):
            module = addon.export_pipeline
            with module.ExportLayers(bpy.context, space, module.export_colors(prefs), module.ExportPerformance(False)) as layers:
                addon.external_tools.complete(module.export_floors(
                    bpy.context, prefs, target, (area, region, space), [(0, camera, 3, 3)], True, layers, 0.98))
        assert (target / '3.svg').exists()
        assert not list(target.glob('*.png')) and not list(target.glob('*.pbm'))
        assert rendered == ['shell.png', 'entity.png'], rendered
        assert traced == ['shell.svg'], traced
        assert bool(shell_calls) == (enabled and mode == 'SHELL')
        assert ('<path' in (target / '1.svg').read_text()) == (enabled and mode == 'FILL')
for obj, color in export_colors.items():
    obj.color = color

# Source SVG cleanup is limited to this export and requires successful GFX.
scene.mlo_name = 'fit_mlo'
addon.floor_cameras.prepare_floor_cameras(scene, [0])
# Room 1 still exists. Both GFX and SVG-only must reject the stale camera set.
for name in ('fit_mlo', ''):
    scene.mlo_name = name
    reports = []
    probe = SimpleNamespace(report=lambda level, message: reports.append(message))
    with patch.object(addon.export_pipeline, 'export_directory') as output:
        assert addon.operator.GTAMINIMAP_OT_make_shot.execute(probe, bpy.context) == {'CANCELLED'}
        assert not output.called and 'Room FloorIDs [0, 1]' in reports[-1], reports
        assert scene.mlo_name == name
scene.mlo_name = 'fit_mlo'
addon.floor_cameras.prepare_floor_cameras(scene, [0, 1])
gfx_name = f'int{addon.gfx_builder.joaat(scene.mlo_name)}.gfx'
for keep, fail in [(True, False), (False, False), (False, True), (True, True)]:
    prefs.keep_source_svg = keep
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='gfx_test_') as folder:
        prefs.output_path = folder
        prefs.jpexs_path = folder
        (Path(folder) / 'ffdec-cli.exe').touch()
        target = Path(folder) / 'Minimap_Untitled'
        target.mkdir()
        (target / 'unrelated.svg').write_text('keep me')
        sources = target / 'Sources' / 'fit_mlo'
        sources.mkdir(parents=True)
        (sources / '3.svg').write_text('previous')
        def fake_floors(context, prefs, work_dir, viewport, cameras, background_slot, *args):
            yield from ()
            for _, _, index, _ in cameras:
                (work_dir / f'{index}.svg').write_text('<svg/>')
            if background_slot:
                (work_dir / '1.svg').write_text('<svg/>')
        def fake_gfx(work_dir, *args, output_dir, performance):
            yield from ()
            assert (work_dir / '3.svg').exists()
            if fail:
                raise RuntimeError('test GFX failure')
            (output_dir / gfx_name).write_bytes(b'GFX')
        op = SimpleNamespace(report=lambda *args: None)
        with patch.object(addon.export_pipeline, 'export_floors', fake_floors), patch.object(addon.gfx_builder, 'gfx_steps', fake_gfx):
            result = addon.operator.GTAMINIMAP_OT_make_shot.execute(op, bpy.context)
        assert result == ({'CANCELLED'} if fail else {'FINISHED'})
        assert (sources / '3.svg').exists() == (keep or fail)
        if keep or fail:
            assert (sources / '3.svg').read_text() == ('previous' if fail else '<svg/>')
        assert (target / 'unrelated.svg').read_text() == 'keep me'
        assert (target / gfx_name).exists() == (not fail)

addon.unregister()
bpy.context.preferences.addons.remove(entry)
print('SETTINGS_TESTS_PASSED: preference migration, quality modes, UI states, background modes/export, '
      'custom margins, real Sollumz door attributes/static/portal rules, visibility restore, collision operator and action order')
