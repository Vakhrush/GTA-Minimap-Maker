bl_info = {
    "name": "GTA Minimap Maker",
    "author": "Bigbigdog",
    "version": (1, 4, 0),
    "blender": (5, 3, 0),
    "location": "View3D > Sidebar > GTA Tools",
    "description": "Create GTA V minimaps using Sollumz 2.9.1.",
    "warning": "",
    "wiki_url": "https://github.com/Vakhrush/GTA-Minimap-Maker/",
    "category": "3D View",
}

import bpy

from bpy.props import StringProperty, BoolProperty
from . import export_session, floor_cameras, operator, panel, preferences, scene_state


modules = (export_session, operator, panel, preferences)


def register():
    bpy.types.Scene.mlo_name = StringProperty(
        name="MLO Name",
        default="",
        update=floor_cameras.remember_camera_mlo,
    )

    bpy.types.Scene.has_basement = BoolProperty(
        name="Has basement",
        default=False
    )

    floor_cameras.register()
    for mod in modules:
        if hasattr(mod, "classes"):
            for cls in mod.classes:
                bpy.utils.register_class(cls)

    addon_entry = bpy.context.preferences.addons.get(__package__)
    if addon_entry is not None:
        preferences.migrate_preferences(addon_entry.preferences)
    scene_state.register()
    bpy.app.handlers.load_pre.append(export_session.stop_export)


def unregister():
    export_session.stop_export()
    bpy.app.handlers.load_pre.remove(export_session.stop_export)
    scene_state.unregister()
    del bpy.types.Scene.has_basement
    del bpy.types.Scene.mlo_name

    for mod in reversed(modules):
        if hasattr(mod, "classes"):
            for cls in reversed(mod.classes):
                bpy.utils.unregister_class(cls)
    floor_cameras.unregister()


if __name__ == "__main__":
    register()
