"""Run with blender --background --factory-startup --python-exit-code 1 --python <this file>."""

import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import bpy


sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('minimap_export_test', root / '__init__.py',
                                              submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
entry = bpy.context.preferences.addons.new()
entry.module = spec.name
addon.register()

op = addon.operator
prefs = entry.preferences
scene = bpy.context.scene
view_layer = bpy.context.view_layer
space = next(area.spaces.active for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
original_camera = scene.camera
portal = scene.objects['Light']
collision = scene.objects['Cube']
bpy.types.Scene.sollumz_show_collisions = bpy.props.BoolProperty(default=True)
scene.render.resolution_x, scene.render.resolution_y = 1234, 987
space.shading.show_cavity = True
original_color = tuple(collision.color)
original_background = tuple(space.shading.background_color)


def hide_portal(context, debug):
    portal.hide_set(True, view_layer=view_layer)
    return []


def hide_collision(debug):
    collision.hide_set(True, view_layer=view_layer)
    scene.sollumz_show_collisions = False


with patch.object(op, 'hide_mlo_doors', hide_portal), patch.object(op, 'hide_collisions', hide_collision):
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
assert collision.hide_get() and portal.hide_get() and not scene.sollumz_show_collisions
assert not space.shading.show_cavity and scene.camera != original_camera
addon.scene_state.active_preview(scene).set_color(collision, (0.25, 0.5, 0.75, 1.0))
assert bpy.ops.gtaminimap.exit_minimap_mode() == {'FINISHED'}
assert not collision.hide_get() and not portal.hide_get() and scene.sollumz_show_collisions
assert tuple(collision.color) == original_color
assert scene.camera == original_camera and space.shading.show_cavity
assert tuple(space.shading.background_color) == original_background
assert (scene.render.resolution_x, scene.render.resolution_y) == (1234, 987)
assert addon.scene_state.active_preview(scene) is None

scene.mlo_name = 'test_mlo'
_, second_floor = addon.floor_cameras.prepare_floor_cameras(scene, [0, 1])
second_camera = second_floor.camera
collision.color = prefs.background_color
space.region_3d.view_perspective = 'CAMERA'
space.show_gizmo = True
space.overlay.show_overlays = True
portal.hide_viewport = True
disabled = collision.copy()
disabled.hide_viewport = True
scene.collection.objects.link(disabled)
local = collision.copy()
local.color = prefs.entity_color
scene.collection.objects.link(local)
collection = bpy.data.collections.new('Hidden during export')
scene.collection.children.link(collection)
grouped = local.copy()
collection.objects.link(grouped)
collection.hide_viewport = True
view_layer.update()
local.hide_set(True, view_layer=view_layer)
scene.render.filepath = '//original'
scene.render.film_transparent = False
scene.render.image_settings.file_format = 'OPEN_EXR'
scene.render.image_settings.color_mode = 'RGBA'
scene.render.image_settings.color_depth = '32'


def export_state():
    render = scene.render
    image = render.image_settings
    return (scene.camera, render.filepath, render.resolution_x, render.resolution_y,
            render.film_transparent, image.file_format, image.color_mode, image.color_depth,
            tuple(space.shading.background_color), space.show_gizmo, space.overlay.show_overlays,
            render.resolution_percentage, tuple((obj, obj.hide_viewport) for obj in scene.objects),
            local.hide_get(view_layer=view_layer), collection.hide_viewport)


initial_state = export_state()

# Exercise transitions between different layers and the boundary between floors.
# The same active layer requires no writes, including across repeated calls.
tiles = []
for color in (prefs.shell_color, prefs.entity_color, (0.7, 0.15, 0.3, 1)):
    tile = collision.copy()
    tile.color = color
    scene.collection.objects.link(tile)
    tiles.append(tile)
view_layer.update()
objects = dict(zip(('shell', 'entity', 'custom', 'walls'), [*tiles, collision]))
baseline = export_state()
stats = addon.export_layers.ExportPerformance(True)
try:
    with addon.export_layers.ExportLayers(bpy.context, space, addon.preferences.export_colors(prefs), stats) as layers:
        for layer in ('shell', 'entity', 'walls', 'custom', 'shell', 'entity'):
            previous = layers.active
            writes = stats.writes
            layers.switch(layer)
            expected = {'shell', 'entity'} if layer == 'entity' else {layer}
            assert all(obj.hide_viewport == (key not in expected) for key, obj in objects.items())
            assert disabled.hide_viewport and local.hide_get(view_layer=view_layer)
            if previous is not None:
                prior = {'shell', 'entity'} if previous == 'entity' else {previous}
                assert stats.writes == writes + len(prior ^ expected)
            writes = stats.writes
            layers.switch(layer)
            assert stats.writes == writes
        raise RuntimeError('interrupted after transition')
except RuntimeError as exc:
    assert str(exc) == 'interrupted after transition'
assert export_state() == baseline
assert 'Layer preparation' in stats.times and 'Visibility switching' in stats.times
# A failed ID render must not leak diagnostic colors or color management.
before_colors = [tuple(obj.color) for obj in tiles]
view = scene.view_settings
view.exposure = 1.5
view.gamma = 1.2
space.shading.show_xray = True
before_view = view.view_transform, view.look, view.exposure, view.gamma, scene.display.render_aa
try:
    with (addon.scene_state.temporary_render_settings(scene, 1024, space),
          addon.export_layers.paint_ids(scene, space, tiles, {'entity': [tiles[1]]})):
        assert not space.shading.show_xray and view.exposure == 0
        raise RuntimeError('ID render failed')
except RuntimeError as exc:
    assert str(exc) == 'ID render failed'
assert before_view == (view.view_transform, view.look, view.exposure, view.gamma, scene.display.render_aa)
assert space.shading.show_xray and before_colors == [tuple(obj.color) for obj in tiles]
space.shading.show_xray = False
view.exposure, view.gamma = 0, 1

# Close shades merge per channel. Overlay never enters the regular Shell group.
def linear(byte):
    return ((byte / 255 + 0.055) / 1.055)**2.4

tiles[0].color = (linear(152), linear(146), linear(149), 1)
tiles[1].color = (linear(210), 0, 0, 1)
tiles[2].color = (linear(213), 0, 0, 1)
def classify(tolerance):
    return addon.export_layers.ExportLayers(bpy.context, space, addon.preferences.export_colors(prefs), stats, tolerance)

layers = classify(3)
assert layers.members['shell'] == [tiles[0]]
assert layers.order[3:] == ['custom_1']
assert len(classify(0).order[3:]) == 3
# Compare bucket lookup against exhaustive sRGB matching, including ties.
from random import Random
rng = Random(140)
shades = {tuple(rng.randrange(256) for _ in range(3)): [i] for i in range(160)}
for tolerance in (0, 1, 3, 19, 64, 128, 255):
    groups, palette = [], []
    for rgb in sorted(shades):
        idx = addon.export_layers.closest(rgb, enumerate(palette), tolerance)
        if idx is None:
            idx = len(groups)
            palette.append(rgb)
            groups.append([])
        groups[idx].extend(shades[rgb])
    assert groups == addon.export_layers.group_shades(shades, tolerance)

with bpy.context.temp_override(selected_objects=[tiles[0]]):
    prefs.custom_paint_color = prefs.shell_color
    prefs.draw_on_top = True
    assert bpy.ops.gtaminimap.apply_color_selected() == {'FINISHED'}
    assert classify(3).members['overlay'] == [tiles[0]]
    assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
    assert classify(3).members['overlay'] == [tiles[0]]
    prefs.draw_on_top = False
    assert bpy.ops.gtaminimap.apply_color_selected() == {'FINISHED'}
    assert classify(3).members['shell'] == [tiles[0]]
    assert bpy.ops.gtaminimap.exit_minimap_mode() == {'FINISHED'}
# Match the real workflow: paint fifty helpers, change the palette and
# verify selection and Draw On Top survive the update.
helpers = []
for _ in range(50):
    helper = tiles[1].copy()
    scene.collection.objects.link(helper)
    helpers.append(helper)
view_layer.update()
area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
window_region = next(r for r in area.regions if r.type == 'WINDOW')
assert prefs.sync_palette
original_shell = tuple(prefs.shell_color)
prefs.draw_on_top = True
with bpy.context.temp_override(selected_objects=helpers):
    assert bpy.ops.gtaminimap.apply_color_selected() == {'FINISHED'}
prefs.shell_color = (0.25, 0.125, 0.5, 1)
assert all(tuple(o.color) == tuple(prefs.shell_color) and o['_gtaminimap_draw_on_top'] for o in helpers)
assert tuple(tiles[1].color) != tuple(prefs.shell_color)
prefs.sync_palette = False
prefs.shell_color = original_shell
assert all(tuple(o.color) == (0.25, 0.125, 0.5, 1) for o in helpers)
prefs.sync_palette = True
assert all(tuple(o.color) == original_shell for o in helpers)
with bpy.context.temp_override(area=area, region=window_region):
    assert bpy.ops.gtaminimap.select_top() == {'FINISHED'}
    assert set(bpy.context.selected_objects) == set(helpers)
    assert bpy.ops.gtaminimap.select_same() == {'FINISHED'}
    assert set(bpy.context.selected_objects) == {*helpers, tiles[0]}
    assert bpy.ops.gtaminimap.select_painted() == {'FINISHED'}
    assert set(bpy.context.selected_objects) == {*helpers, tiles[0]}
    assert bpy.ops.gtaminimap.select_unassigned() == {'FINISHED'}
    assert set(bpy.context.selected_objects) == set(tiles[1:])
    for i, obj in enumerate(helpers):
        obj.color = (linear(5 * i), 0.2, 0.1, 1)
    assert addon.export_pipeline.workload_warning(bpy.context, 'FLOOR')
for obj in helpers:
    bpy.data.objects.remove(obj, do_unlink=True)
prefs.draw_on_top = False
print('PALETTE_SELECTION_PASSED')
# Restore this fixture's second floor after Refresh used the no-MLO fallback.
addon.floor_cameras.prepare_floor_cameras(scene, [0, 1])
for tile in tiles:
    bpy.data.objects.remove(tile, do_unlink=True)
view_layer.update()
assert export_state() == initial_state

gfx_name = f'int{addon.gfx_builder.joaat(scene.mlo_name)}.gfx'
gfx_calls = []
render_calls = []
failure = None


def fake_render(**kwargs):
    path = Path(scene.render.filepath)
    render_calls.append(path.stem)
    assert path.stem == 'walls', 'a layer containing only hidden objects was rendered'
    assert disabled.hide_viewport and not collision.hide_viewport
    assert local.hide_get(view_layer=view_layer) and not local.hide_viewport
    assert collection.hide_viewport and not grouped.hide_viewport
    if path.stem == 'walls' and scene.camera == second_camera:
        if failure == 'cancel':
            return {'CANCELLED'}
        if failure == 'missing':
            return {'FINISHED'}
        if failure == 'exception':
            raise RuntimeError('simulated OpenGL failure')
    if failure == 'pbm' and scene.camera == second_camera:
        path.write_bytes(b'bad PNG')
        return {'FINISHED'}
    image = bpy.data.images.new('tiny_render', width=2, height=2, alpha=True)
    try:
        alpha = 0.0 if failure == 'empty' and scene.camera == second_camera else 1.0
        image.pixels[:] = [0.5, 0.5, 0.5, alpha] * 4
        image.filepath_raw, image.file_format = str(path), 'PNG'
        image.save()
    finally:
        bpy.data.images.remove(image)
    return {'FINISHED'}


def fake_trace(pbm, svg):
    yield from ()
    assert pbm.read_bytes().startswith(b'P4\n2 2\n')
    if failure == 'potrace' and svg.stem == 'walls' and scene.camera == second_camera:
        raise RuntimeError('simulated Potrace failure')
    if failure == 'trace_timeout' and scene.camera == second_camera:
        raise RuntimeError('Potrace timed out after 120 seconds.')
    if failure == 'svg' and scene.camera == second_camera:
        svg.write_text('<invalid/>')
        return True
    if failure == 'specks' and scene.camera == second_camera:
        svg.write_text('<svg><g><path d=" "/></g></svg>')
        return True
    svg.write_text('<svg viewBox="0 0 2 2"><g fill="#000000"><path d="M0 0L2 0L2 2Z"/></g></svg>')
    return True


def fake_gfx(work_dir, mlo_name, floor_data, *, output_dir, performance):
    yield from ()
    assert export_state() == initial_state
    assert [character_id for character_id, _, _ in floor_data] == [3, 5]
    assert {path.name for path in work_dir.iterdir()} == {'1.svg', '3.svg', '5.svg'}
    assert output_dir == work_dir and work_dir.parent == target
    assert (target / gfx_name).read_bytes() == b'old'
    assert (sources / '3.svg').read_text() == 'old floor'
    gfx_calls.append(failure)
    if failure == 'gfx':
        raise RuntimeError('simulated FFDec failure')
    if failure == 'gfx_timeout':
        raise RuntimeError('FFDec (-importShapes) timed out after 180 seconds.')
    (output_dir / gfx_name).write_bytes(b'new')


class RenderBpy:
    ops = SimpleNamespace(render=SimpleNamespace(opengl=fake_render))

    def __getattr__(self, name):
        return getattr(bpy, name)


prefs.background_enabled = True
prefs.background_mode = 'FILL'
prefs.keep_source_svg = False
with patch.object(addon.export_pipeline, 'bpy', RenderBpy()), patch.object(addon.svg_builder, 'potrace_steps', fake_trace), \
        patch.object(addon.gfx_builder, 'gfx_steps', fake_gfx):
    with tempfile.TemporaryDirectory(dir=root / 'tests') as folder:
        good_directory = Path(folder)
        prefs.output_path = folder
        target = good_directory / 'Minimap_Untitled'

        def expect_preflight_error(detail):
            try:
                bpy.ops.gtaminimap.make_shot()
            except RuntimeError as exc:
                assert detail in str(exc), exc
            else:
                raise AssertionError(f'Expected preflight error: {detail}')
            assert export_state() == initial_state
            assert not render_calls and not gfx_calls

        prefs.jpexs_path = ''
        with patch.object(addon.svg_builder, 'POTRACE', good_directory / 'absent.exe'):
            expect_preflight_error('Potrace is missing')
        expect_preflight_error('Set JPEXS Folder')
        prefs.jpexs_path = folder
        expect_preflight_error('FFDec was not found')
        assert not target.exists()

        (good_directory / 'ffdec-cli.exe').touch()
        prefs.output_path = str(good_directory / 'missing')
        expect_preflight_error('Output Path is not an existing folder')
        prefs.output_path = folder
        target.write_text('existing file at the export folder path')
        expect_preflight_error('Cannot write to the export folder')
        target.unlink()

        second_floor.camera = None
        assert bpy.ops.gtaminimap.make_shot() == {'CANCELLED'}
        assert not render_calls and not target.exists()
        second_camera.name = 'Renamed upper camera'
        second_floor.camera = second_camera
        second_camera.data.shift_x = 0.25
        assert bpy.ops.gtaminimap.make_shot() == {'CANCELLED'}
        assert not render_calls and not target.exists()
        assert second_camera.data.shift_x == 0.25
        second_camera.data.shift_x = 0.0

        prefs.jpexs_path = ''
        scene.mlo_name = '  '
        with patch.object(addon.export_pipeline, 'ExportLayers', wraps=addon.export_layers.ExportLayers) as prepare:
            assert bpy.ops.gtaminimap.make_shot() == {'FINISHED'}
            assert prepare.call_count == 1, 'both floors must share the same layer snapshot'
        sources = target / 'Sources' / 'test_mlo'
        assert {item.name for item in sources.iterdir()} == {'3.svg', '5.svg'}
        assert render_calls and not gfx_calls and export_state() == initial_state
        scene.mlo_name = 'test_mlo'

    for failure, detail in [('cancel', 'CANCELLED'), ('missing', 'did not write a PNG'),
                            ('exception', 'simulated OpenGL failure'), ('potrace', 'simulated Potrace failure'),
                            ('pbm', 'PNG to PBM'), ('svg', 'Potrace SVG validation'),
                            ('empty', 'No visible geometry'), ('specks', 'No visible geometry'),
                            ('trace_timeout', 'Potrace timed out'), ('gfx_timeout', 'FFDec (-importShapes) timed out'),
                            ('gfx', 'simulated FFDec failure'), (None, '')]:
        with tempfile.TemporaryDirectory(dir=root / 'tests') as folder:
            prefs.output_path = folder
            prefs.jpexs_path = folder
            (Path(folder) / 'ffdec-cli.exe').touch()
            target = Path(folder) / 'Minimap_Untitled'
            sources = target / 'Sources' / 'test_mlo'
            sources.mkdir(parents=True)
            (sources / '3.svg').write_text('old floor')
            (target / gfx_name).write_bytes(b'old')
            (target / 'unrelated.png').write_bytes(b'unrelated')
            try:
                assert bpy.ops.gtaminimap.make_shot() == {'FINISHED'} and failure is None
            except RuntimeError as exc:
                assert failure is not None and detail in str(exc), exc
                if failure in ('empty', 'specks'):
                    assert 'FloorID 1:' in str(exc), exc
                elif failure not in ('gfx', 'gfx_timeout'):
                    assert 'FloorID 1: walls layer' in str(exc), exc
            assert export_state() == initial_state, failure
            assert {path.name for path in target.iterdir() if path.is_dir()} == {'Sources'}, failure
            assert (target / 'unrelated.png').read_bytes() == b'unrelated'
            assert (target / gfx_name).read_bytes() == (b'old' if failure else b'new')
            assert not (sources / '1.svg').exists()
            if failure:
                assert (sources / '3.svg').read_text() == 'old floor' and not (sources / '5.svg').exists()
            else:
                assert not list(target.rglob('*.svg'))

assert gfx_calls == ['gfx_timeout', 'gfx', None]
addon.unregister()
bpy.context.preferences.addons.remove(entry)
del bpy.types.Scene.sollumz_show_collisions
print('EXPORT_STATE_TESTS_PASSED')
