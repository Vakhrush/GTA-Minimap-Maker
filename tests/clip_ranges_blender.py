"""Run like floor_geometry_blender.py; includes its regression tests and clipping checks."""

from pathlib import Path
import runpy

import bpy
from mathutils import Vector

state = runpy.run_path(str(Path(__file__).with_name('floor_geometry_blender.py')))
geometry = state['geometry']
camera = bpy.data.objects.new('clipping_test', bpy.data.cameras.new('clipping_test'))
bpy.context.scene.collection.objects.link(camera)
camera.data.type = 'ORTHO'
camera.data.ortho_scale = 120

for lower, upper, z in [(-4, 0, -0.4), (0, 4, 3.6), (4, 8, 7.6), (10, 15, 12)]:
    camera.location = (11, 12, z)
    bpy.context.view_layer.update()
    log = []
    geometry.set_camera_clipping(camera, lower, upper, log.append)
    assert abs(camera.data.clip_end - (z - lower + 0.01 * (upper - lower))) < 1e-5
    assert camera.data.ortho_scale == 120 and tuple(camera.location)[:2] == (11, 12)
    assert tuple(camera.rotation_euler) == (0, 0, 0)
    assert log and 'visible Z=' in log[0]

    # Verify Blender's actual projection: the near/far planes map to -1/+1.
    projection = camera.calc_matrix_camera(bpy.context.evaluated_depsgraph_get(), x=2048, y=2048)
    for distance, expected in [(camera.data.clip_start, -1), (camera.data.clip_end, 1)]:
        projected = projection @ Vector((0, 0, -distance, 1))
        assert abs(projected.z / projected.w - expected) < 1e-4
    floor_point = projection @ Vector((0, 0, lower - z, 1))
    below_margin = projection @ Vector((0, 0, lower - 0.02 * (upper - lower) - z, 1))
    assert -1 < floor_point.z / floor_point.w < 1
    assert below_margin.z / below_margin.w > 1

# Invalid orientation/position/type must not change existing clipping.
saved = (camera.data.clip_start, camera.data.clip_end)
for mode in ('rotated', 'outside', 'perspective'):
    camera.rotation_euler = (0.2 if mode == 'rotated' else 0, 0, 0)
    camera.location.z = 100 if mode == 'outside' else 3.6
    camera.data.type = 'PERSP' if mode == 'perspective' else 'ORTHO'
    bpy.context.view_layer.update()
    try:
        geometry.set_camera_clipping(camera, 0, 4, lambda _: None)
    except ValueError:
        pass
    else:
        raise AssertionError(f'Expected rejection for {mode}')
    assert (camera.data.clip_start, camera.data.clip_end) == saved

print('CLIP_RANGES_TESTS_PASSED: actual Blender clip projection, 1% margin, independent floor ranges, '
      'actual camera height, unrelated settings preserved, invalid setup unchanged')
