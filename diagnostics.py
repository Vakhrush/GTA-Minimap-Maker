"""Optional console logging shared by preparation and export."""

import bpy


def debug_enabled(category):
    addon = bpy.context.preferences.addons.get(__package__)
    return bool(
        addon and getattr(addon.preferences, "debug_info", False)
        and getattr(addon.preferences, f"debug_{category}", False)
    )


def debug_print(category, *args, **kwargs):
    if debug_enabled(category):
        print(*args, **kwargs)
