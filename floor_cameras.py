"""Scene-local floor camera links and their saved manual ranges."""

import bpy
from bpy.props import (
    BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
    IntProperty, PointerProperty, StringProperty,
)

from .camera_geometry import camera_vertical_range


def floor_camera_name(floor_id):
    return 'MinimapCam_basement' if floor_id == -1 else f'MinimapCam_{floor_id + 1}floor'


def _seed_manual_range(settings, _context):
    if settings.mode != 'MANUAL_Z' or settings.manual_initialized:
        return
    if settings.camera is not None:
        try:
            settings.lower_z, settings.upper_z = camera_vertical_range(settings.camera)
        except ValueError:
            pass
    settings.manual_initialized = True


class GTAMINIMAP_PG_floor_camera(bpy.types.PropertyGroup):
    mlo_name: StringProperty()
    floor_id: IntProperty()
    active: BoolProperty()
    camera: PointerProperty(type=bpy.types.Object)
    mode: EnumProperty(
        name='Mode',
        items=(('AUTO', 'Auto', 'Detect the visible range during Refresh Minimap Mode'),
               ('MANUAL_Z', 'Manual Z', 'Use the saved world Z boundaries for this floor')),
        update=_seed_manual_range,
    )
    manual_initialized: BoolProperty()
    lower_z: FloatProperty(name='Bottom Z', description='Bottom of the visible range in world space', unit='LENGTH')
    upper_z: FloatProperty(name='Top Z', description='Top of the visible range in world space', default=3.0, unit='LENGTH')


def floor_entries(scene):
    # A cleared MLO Name is also how the user requests SVG-only export.
    name = scene.mlo_name.strip() or scene.gtaminimap_last_camera_mlo
    return sorted((entry for entry in scene.gtaminimap_floor_cameras if entry.mlo_name == name and entry.active),
                  key=lambda entry: entry.floor_id)


def remember_camera_mlo(scene, _context):
    name = scene.mlo_name.strip()
    if name and any(entry.mlo_name == name and entry.active for entry in scene.gtaminimap_floor_cameras):
        scene.gtaminimap_last_camera_mlo = name


def linked_camera(scene, entry):
    camera = entry.camera
    if camera is not None and camera.type == 'CAMERA' and scene.objects.get(camera.name) == camera:
        return camera
    return None


def visible_floor_entries(scene):
    return [entry for entry in floor_entries(scene) if linked_camera(scene, entry) is not None]


def selected_floor(scene, cameras):
    return next((entry for entry in cameras if entry.floor_id == scene.gtaminimap_selected_floor), cameras[0])


def _minimap_collection(scene):
    children = scene.collection.children
    collection = next((child for child in children if child.get('_gtaminimap_cameras')), None)
    if collection is None:
        collection = children.get('Minimap')
    if collection is None:
        collection = bpy.data.collections.new('Minimap')
        collection['_gtaminimap_cameras'] = True
        children.link(collection)
    return collection


def prepare_floor_cameras(scene, floor_ids):
    name = scene.mlo_name.strip()
    scene.gtaminimap_last_camera_mlo = name
    saved = scene.gtaminimap_floor_cameras
    indices = {entry.floor_id: index for index, entry in enumerate(saved) if entry.mlo_name == name}
    claimed = {entry.camera for entry in saved if entry.camera is not None}
    for floor_id, index in indices.items():
        saved[index].active = floor_id in floor_ids

    for floor_id in floor_ids:
        if floor_id not in indices:
            indices[floor_id] = len(saved)
            entry = saved.add()
            entry.mlo_name, entry.floor_id = name, floor_id
        else:
            entry = saved[indices[floor_id]]
        entry.active = True
        camera = linked_camera(scene, entry)
        if camera is None:
            camera_name = floor_camera_name(floor_id)
            camera = scene.objects.get(camera_name)
            if camera is None or camera.type != 'CAMERA' or camera in claimed:
                data = bpy.data.cameras.new(camera_name)
                data.type = 'ORTHO'
                camera = bpy.data.objects.new(camera_name, data)
                _minimap_collection(scene).objects.link(camera)
                camera.location.z = float(floor_id)
                camera.lock_rotation = (True, True, True)
            entry.camera = camera
            claimed.add(camera)
    # Adding items to a Blender CollectionProperty can invalidate earlier RNA references.
    return [saved[indices[floor_id]] for floor_id in floor_ids]


def register():
    bpy.utils.register_class(GTAMINIMAP_PG_floor_camera)
    bpy.types.Scene.gtaminimap_floor_cameras = CollectionProperty(type=GTAMINIMAP_PG_floor_camera)
    bpy.types.Scene.gtaminimap_last_camera_mlo = StringProperty()
    bpy.types.Scene.gtaminimap_selected_floor = IntProperty()


def unregister():
    del bpy.types.Scene.gtaminimap_selected_floor
    del bpy.types.Scene.gtaminimap_last_camera_mlo
    del bpy.types.Scene.gtaminimap_floor_cameras
    bpy.utils.unregister_class(GTAMINIMAP_PG_floor_camera)
