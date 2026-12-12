"""Run like camera_fitting_blender.py; tests frame fitting and temporary MLO visibility."""

from pathlib import Path
import runpy

import bpy
from mathutils import Vector

state = runpy.run_path(str(Path(__file__).with_name('camera_fitting_blender.py')))
addon, geometry, scene = state['addon'], state['geometry'], bpy.context.scene
addon.register()
collection = bpy.data.collections.new('hidden_mlo_collection')
scene.collection.children.link(collection)
root = bpy.data.objects.new('fit_mlo', None)
collection.objects.link(root)
scene.mlo_name = root.name
mesh = bpy.data.meshes.new('fit_mesh')
mesh.from_pydata([(10, 20, 0), (130, 20, 0), (130, 80, 0), (10, 80, 0),
                  (40, 30, 4), (60, 30, 4), (60, 130, 4), (40, 130, 4)],
                 [], [(0, 1, 2, 3), (4, 5, 6, 7)])
child = bpy.data.objects.new('fit_child', mesh)
collection.objects.link(child)
child.parent = root
camera = bpy.data.objects.new('fit_camera', bpy.data.cameras.new('fit_camera'))
scene.collection.objects.link(camera)
camera.data.type = 'ORTHO'
camera.data.clip_start, camera.data.clip_end = 0.001, 3.64
camera.location.z = 3.6
corners = [(10, 20, 0), (130, 20, 0), (130, 80, 0), (10, 80, 0)]

for fit in ('AUTO', 'HORIZONTAL', 'VERTICAL'):
    camera.data.sensor_fit = fit
    for x, y, pixel_x in [(2048, 2048, 1), (1920, 1080, 1), (1080, 1920, 1), (2048, 2048, 2)]:
        scene.render.resolution_x, scene.render.resolution_y = x, y
        scene.render.pixel_aspect_x, scene.render.pixel_aspect_y = pixel_x, 1
        camera.data.ortho_scale = 0.1
        bpy.context.view_layer.update()
        geometry.fit_camera(bpy.context, camera, lambda _: None)
        bpy.context.view_layer.update()
        state['close'](camera.matrix_world.translation, (70, 50, 3.6))
        projection = camera.calc_matrix_camera(bpy.context.evaluated_depsgraph_get(), x=x, y=y,
                                               scale_x=pixel_x, scale_y=1)
        view = camera.matrix_world.inverted()
        projected = [projection @ view @ Vector((*point, 1)) for point in corners]
        max_extent = max(max(abs(point.x / point.w), abs(point.y / point.w)) for point in projected)
        assert abs(max_extent - 1 / 1.01) < 1e-4, (fit, x, y, pixel_x, max_extent)
        assert abs(camera.data.clip_end - 3.64) < 1e-5 and camera.data.clip_start < 0.002

scene.render.resolution_x = scene.render.resolution_y = 2048
scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1
camera.data.sensor_fit = 'AUTO'
camera.location.z = 7.6
bpy.context.view_layer.update()
geometry.fit_camera(bpy.context, camera, lambda _: None)
bpy.context.view_layer.update()
state['close'](camera.matrix_world.translation, (50, 80, 7.6))
assert abs(camera.data.ortho_scale - 101) < 1e-4
camera.location.z = 3.6
layer = bpy.context.view_layer.layer_collection.children[collection.name]

for mode in ('eye', 'monitor', 'collection_hide', 'layer_hide', 'exclude'):
    if mode == 'eye':
        root.hide_set(True)
        child.hide_set(True)
    elif mode == 'monitor':
        root.hide_viewport = child.hide_viewport = True
    elif mode == 'collection_hide':
        collection.hide_viewport = True
    elif mode == 'layer_hide':
        layer.hide_viewport = True
    else:
        layer.exclude = True
    bpy.context.view_layer.update()
    assert not root.visible_get()
    before = (root.hide_viewport, child.hide_viewport, collection.hide_viewport, layer.hide_viewport, layer.exclude)
    geometry.fit_camera(bpy.context, camera, lambda _: None)
    bpy.context.view_layer.update()
    assert not root.visible_get()
    assert before == (root.hide_viewport, child.hide_viewport, collection.hide_viewport, layer.hide_viewport, layer.exclude)
    if mode == 'eye':
        assert root.hide_get() and child.hide_get()
    assert abs(camera.data.ortho_scale - 121.2) < 1e-4
    # Force a failure after revealing the hierarchy, and verify restoration.
    camera.data.shift_x = 0.1
    old_location, old_scale = tuple(camera.location), camera.data.ortho_scale
    try:
        geometry.fit_camera(bpy.context, camera, lambda _: None)
    except ValueError:
        pass
    else:
        raise AssertionError('Expected shifted-camera rejection')
    assert not root.visible_get() and tuple(camera.location) == old_location
    assert camera.data.ortho_scale == old_scale
    assert before == (root.hide_viewport, child.hide_viewport, collection.hide_viewport, layer.hide_viewport, layer.exclude)
    camera.data.shift_x = 0
    layer.exclude = layer.hide_viewport = collection.hide_viewport = False
    root.hide_viewport = child.hide_viewport = False
    bpy.context.view_layer.update()
    root.hide_set(False)
    child.hide_set(False)

# Refresh uses its final square output dimensions, not a stale viewport aspect,
# and restores a hidden hierarchy after fitting both cameras independently.
mlo = scene.ytyps[0].archetypes.add()
mlo.name, mlo.type = root.name, 'sollumz_archetype_mlo'
for name, floor_id in [('limbo', 0), ('floor0', 0), ('floor1', 1)]:
    room = mlo.rooms.add()
    room.name, room.floor_id = name, floor_id
lower, upper = [entry.camera for entry in addon.floor_cameras.prepare_floor_cameras(scene, [0, 1])]
for cam, z in ((lower, 3.6), (upper, 7.6)):
    cam.location.z = z
    cam.data.clip_start, cam.data.clip_end = 0.001, 3.64
root.hide_set(True)
child.hide_set(True)
scene.render.resolution_x, scene.render.resolution_y = 1920, 1080
assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
assert root.hide_get() and child.hide_get()
assert scene.render.resolution_x == scene.render.resolution_y
assert abs(lower.data.ortho_scale - 121.2) < 1e-4
assert abs(upper.data.ortho_scale - 101) < 1e-4
state['close'](lower.matrix_world.translation, (70, 50, 3.6))
state['close'](upper.matrix_world.translation, (50, 80, 7.6))
scene.render.resolution_x, scene.render.resolution_y = 1920, 1080
lower.location.x = -100
lower.data.ortho_scale = 5
clips = lower.data.clip_start, lower.data.clip_end
assert bpy.ops.gtaminimap.fit_camera(floor_id=0) == {'FINISHED'}
bpy.context.view_layer.update()
state['close'](lower.matrix_world.translation, (70, 50, 3.6))
assert abs(lower.data.ortho_scale - 121.2) < 1e-4
assert clips == (lower.data.clip_start, lower.data.clip_end)
assert (scene.render.resolution_x, scene.render.resolution_y) == (1920, 1080)
assert root.hide_get() and child.hide_get()
assert abs(upper.data.ortho_scale - 101) < 1e-4
addon.unregister()
print('VISIBILITY_TESTS_PASSED: exact projected 1% margin, sensor fit, portrait/landscape/pixel aspect, '
      'independent floor scale, hidden hierarchy and collections restored on success and failure')
