"""Link manual paint to a named palette slot without changing layer priority."""

from . import export_session
from .export_layers import closest, rgb8
from .preferences import export_colors
from .scene_state import active_preview


def match(color, colors, tolerance):
    return closest(rgb8(color), ((key, rgb8(value)) for key, value in colors.items()), tolerance)


def resolve_paint(obj, prefs, colors):
    paint = tuple(obj['_gtaminimap_paint'])
    if prefs and prefs.sync_palette:
        if '_gtaminimap_palette' not in obj:
            # Upgrade paint saved before palette links existed on first Refresh.
            obj['_gtaminimap_palette'] = match(paint, colors, prefs.color_tolerance) or ''
        target = colors.get(obj.get('_gtaminimap_palette'))
        if target is not None and paint != target:
            obj['_gtaminimap_paint'] = target
            return target
    return paint


def sync_colors(prefs, context):
    scene = getattr(context, 'scene', None)
    if scene is None or export_session.active is not None:
        return
    preview = active_preview(scene)
    colors = export_colors(prefs)
    if preview:
        for obj, role in preview.auto_roles.items():
            try:
                if '_gtaminimap_paint' not in obj:
                    preview.set_color(obj, colors[role])
            except ReferenceError:
                continue
        for space in preview.shading:
            try:
                space.shading.background_color = colors['walls'][:3]
            except ReferenceError:
                continue
    if not prefs.sync_palette:
        return
    for obj in scene.objects:
        if '_gtaminimap_paint' not in obj or not obj.is_editable:
            continue
        old = tuple(obj['_gtaminimap_paint'])
        target = resolve_paint(obj, prefs, colors)
        if preview:
            preview.set_color(obj, target)
        elif rgb8(obj.color) == rgb8(old):
            # Do not overwrite display colors restored by Exit Minimap Mode.
            obj.color = target
