"""Run like clip_ranges_blender.py; adds geometric camera centering regressions."""

import math
from pathlib import Path
import runpy
import sys

import bpy
from mathutils import Matrix

state = runpy.run_path(str(Path(__file__).with_name('clip_ranges_blender.py')))
addon = state['state']['addon']
addon.register()
geometry = sys.modules[addon.__name__ + '.camera_geometry']
scene = bpy.context.scene


def mesh_object(name, vertices, faces, parent=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.parent = parent
    return obj


def close(actual, expected):
    assert all(abs(a - b) < 1e-4 for a, b in zip(actual, expected)), (actual, expected)


root = bpy.data.objects.new('centering_mlo', None)
scene.collection.objects.link(root)
root.location = (100, 20, 3)
root.scale = (2, 3, 2)
root.rotation_euler.z = math.pi / 2
nested = bpy.data.objects.new('nested', None)
scene.collection.objects.link(nested)
nested.parent = root
child = mesh_object('crossing_triangle', [(-10, -2, -2), (10, -2, 2), (10, 2, 2),
                                        (10000, 10000, 0)], [(0, 1, 2)], nested)
child.modifiers.new('triangulation', 'TRIANGULATE')
# A loose vertex, hidden child, out-of-range child, and unrelated mesh must not
# change the bounds. No triangle vertex is inside the first camera's Z slab.
hidden = mesh_object('hidden_child', [(-100, -100, 1), (100, -100, 1), (100, 100, 1)], [(0, 1, 2)], root)
hidden.hide_set(True)
mesh_object('outside_slab', [(-100, -100, 100), (100, -100, 100), (100, 100, 100)], [(0, 1, 2)], root)
mesh_object('unrelated', [(-1000, -1000, 4), (1000, -1000, 4), (1000, 1000, 4)], [(0, 1, 2)])
scene.mlo_name = root.name
camera = bpy.data.objects.new('center_camera', bpy.data.cameras.new('center_camera'))
scene.collection.objects.link(camera)
camera.data.type = 'ORTHO'
camera.data.ortho_scale = 0.25  # Deliberately too small; not a bounds filter.
camera.location = (-999, -999, 6)
camera.data.clip_start, camera.data.clip_end = 1, 3
bpy.context.view_layer.update()
close(geometry.visible_geometry_bounds(bpy.context, camera, lambda _: None), (97, 106, 20, 30))
settings = (camera.data.clip_start, camera.data.clip_end, camera.data.ortho_scale)
rotation = tuple(camera.rotation_euler)
log = []
geometry.center_camera(bpy.context, camera, log.append)
bpy.context.view_layer.update()
close(camera.matrix_world.translation, (101.5, 25, 6))
assert log and 'world position=' in log[-1]
assert (camera.data.clip_start, camera.data.clip_end, camera.data.ortho_scale) == settings
assert tuple(camera.rotation_euler) == rotation

camera.location.z = 8
bpy.context.view_layer.update()
geometry.center_camera(bpy.context, camera, lambda _: None)
bpy.context.view_layer.update()
close(camera.matrix_world.translation, (100, 35, 8))

# Mesh-root and parented-camera cases preserve world Z, rotation and camera data.
scene.mlo_name = child.name
parent = bpy.data.objects.new('centering_camera_parent', None)
scene.collection.objects.link(parent)
parent.location = (4, 6, 0)
parent.rotation_euler.z = 0.2
parent.scale = (2, 3, 1)
camera.parent = parent
camera.matrix_parent_inverse = Matrix.Translation((2, 3, 0))
camera.delta_location = (0.2, 0.4, 0)
bpy.context.view_layer.update()
before = camera.matrix_world.copy()
geometry.center_camera(bpy.context, camera, lambda _: None)
bpy.context.view_layer.update()
close(camera.matrix_world.translation, (100, 35, before.translation.z))
assert all(abs(before[i][j] - camera.matrix_world[i][j]) < 1e-5 for i in range(3) for j in range(3))

camera.location.z = 300
bpy.context.view_layer.update()
unchanged = tuple(camera.location)
try:
    geometry.center_camera(bpy.context, camera, lambda _: None)
except ValueError as exc:
    assert 'no visible MLO geometry' in str(exc)
else:
    raise AssertionError('An empty slab must not move the camera')
assert tuple(camera.location) == unchanged

# Refresh integration: retained/manual clipping still allows Stage 4 when this
# sloping fixture deliberately supplies no horizontal floor-height evidence.
scene.mlo_name = root.name
mlo = scene.ytyps[0].archetypes.add()
mlo.name, mlo.type = root.name, 'sollumz_archetype_mlo'
for name, floor_id in [('limbo', 0), ('lower_room', 0), ('upper_room', 1)]:
    room = mlo.rooms.add()
    room.name, room.floor_id = name, floor_id
lower, upper = [entry.camera for entry in addon.floor_cameras.prepare_floor_cameras(scene, [0, 1])]
for cam, z in ((lower, 6), (upper, 8)):
    cam.parent = None
    cam.constraints.clear()
    cam.rotation_euler = (0, 0, 0)
    cam.location = (-999, -999, z)
    cam.data.type = 'ORTHO'
    cam.data.clip_start, cam.data.clip_end, cam.data.ortho_scale = 1, 3, 0.25
assert bpy.ops.gtaminimap.prepare_scene() == {'FINISHED'}
close(lower.matrix_world.translation, (101.5, 25, 6))
close(upper.matrix_world.translation, (100, 35, 8))
addon.unregister()
print('CAMERA_FITTING_TESTS_PASSED: exact edge intersections, independent floor centers, nested/world transforms, '
      'visibility, mesh root, parented camera, empty slab, Refresh integration, unrelated settings preserved')
