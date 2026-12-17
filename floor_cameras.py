"""Scene-local floor camera links and their saved manual ranges."""

import bpy
from bpy.props import (
    BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
    IntProperty, PointerProperty, StringProperty,
)

from .diagnostics import debug_enabled, debug_print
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


def detect_floor_ids(scene):
    """Read every Room in the target Sollumz 2.9 MLO, independent of selection."""
    ytyps = getattr(scene, 'ytyps', ())
    mlos = [a for ytyp in ytyps for a in ytyp.archetypes
            if a.type == 'sollumz_archetype_mlo']
    name = scene.mlo_name.strip()
    archetype = None
    if name:
        matches = [a for a in mlos if a.name == name]
        if len(matches) == 1:
            archetype = matches[0]
        elif len(matches) > 1:
            return [0], "Multiple MLO archetypes match MLO Name. Please use a unique MLO name and refresh again."
        else:
            return [0], "MLO Name was not found. Please enter the MLO archetype name and refresh again."
    else:
        index = getattr(scene, 'ytyp_index', -1)
        if 0 <= index < len(ytyps):
            selected = ytyps[index].selected_archetype
            if selected is not None and selected.type == 'sollumz_archetype_mlo':
                archetype = selected
        if archetype is None:
            if len(mlos) == 1:
                archetype = mlos[0]
            elif len(mlos) > 1:
                return [0], "Multiple MLO archetypes found. Please enter MLO Name manually and refresh again."
            else:
                return [0], "MLO could not be detected automatically. Please enter MLO Name manually and refresh again."
        scene.mlo_name = archetype.name

    rooms = list(archetype.rooms)
    debug_print("scene", f"[Minimap] MLO: {archetype.name}")
    debug_print("scene", f"[Minimap] Rooms / FloorIDs: {[(r.name, r.floor_id) for r in rooms]}")
    if not rooms:
        return [0], "The MLO has no Rooms. Using one default floor; assign Room FloorIDs and refresh again."
    floor_ids = sorted({room.floor_id for room in rooms})
    debug_print("scene", f"[Minimap] Detected FloorIDs: {floor_ids}")
    if any(floor_id < -1 or floor_id > 3 for floor_id in floor_ids):
        return [0], "Room FloorIDs outside -1..3 are not supported by the current GFX template. Using one default floor."
    return floor_ids, None


def export_floor_ids(scene):
    if scene.gtaminimap_floor_cameras:
        return [entry.floor_id for entry in floor_entries(scene)]
    return list(scene.get('_gtaminimap_floor_ids', [0]))


def validate_export_floors(scene, floor_ids):
    name = scene.mlo_name.strip() or scene.gtaminimap_last_camera_mlo
    if not name:
        return
    matches = [a for ytyp in getattr(scene, 'ytyps', ()) for a in ytyp.archetypes
               if a.type == 'sollumz_archetype_mlo' and a.name == name]
    if len(matches) > 1:
        raise ValueError(f'Multiple MLOs named {name}. Use a unique MLO Name and refresh.')
    if not matches:
        return  # Standalone camera setups do not require Sollumz.
    current = sorted({room.floor_id for room in matches[0].rooms}) or [0]
    if any(i < -1 or i > 3 for i in current):
        raise ValueError(f'Unsupported Room FloorIDs {current}. Use -1 through 3 and refresh.')
    if sorted(floor_ids) != current:
        raise ValueError(f'{name}: Room FloorIDs {current} differ from camera FloorIDs {floor_ids}. '
                         'Run Refresh Minimap Mode.')


def active_floor_cameras(scene, floor_ids=None):
    if floor_ids is None:
        floor_ids = export_floor_ids(scene)
    entries = {entry.floor_id: entry for entry in floor_entries(scene)}
    cameras = []
    for floor_id in floor_ids:
        if floor_id in entries:
            obj = linked_camera(scene, entries[floor_id])
        else:
            # Older .blend files can still export their named cameras before Refresh.
            obj = scene.objects.get(floor_camera_name(floor_id))
        if obj is not None and obj.type == 'CAMERA':
            svg_index = 2 * floor_id + 3
            cameras.append((floor_id, obj, svg_index, svg_index))
    if debug_enabled("scene"):
        used = {camera.name for _, camera, _, _ in cameras}
        unused = sorted(obj.name for obj in scene.objects
                        if obj.type == 'CAMERA' and obj.name.startswith('MinimapCam_') and obj.name not in used)
        debug_print("scene", f"[Minimap] Active FloorIDs: {floor_ids}")
        debug_print("scene", f"[Minimap] Used cameras: {[camera.name for _, camera, _, _ in cameras]}")
        debug_print("scene", f"[Minimap] Unused cameras: {unused}")
    return cameras


def camera_setup_message(floor_id, camera, floor_bounds):
    floor_z = f"[{floor_bounds[0]:.4f}, {floor_bounds[1]:.4f}]" if floor_bounds is not None else "not detected"
    try:
        lower, upper = camera_vertical_range(camera)
        visible_z = f"[{lower:.4f}, {upper:.4f}]"
    except ValueError:
        visible_z = "unavailable"
    x, y, z = camera.matrix_world.translation
    data = camera.data
    return (
        f"[Camera Setup] FloorID {floor_id} ({camera.name}): floor Z={floor_z}, visible Z={visible_z}, "
        f"position=({x:.4f}, {y:.4f}, {z:.4f}), clip=[{data.clip_start:.4f}, {data.clip_end:.4f}], "
        f"orthographic_scale={data.ortho_scale:.4f}"
    )
