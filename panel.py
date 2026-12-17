import bpy

from . import export_session
from .floor_cameras import selected_floor, visible_floor_entries


class GTAMINIMAP_MT_floor_cameras(bpy.types.Menu):
    bl_label = 'Select Floor'

    def draw(self, context):
        for entry in visible_floor_entries(context.scene):
            button = self.layout.operator('gtaminimap.view_camera', text=f'FloorID {entry.floor_id}')
            button.floor_id = entry.floor_id


def section(layout, key, title, *, closed=True):
    header, body = layout.panel('gtaminimap_' + key, default_closed=closed)
    header.label(text=title)
    return body


def draw_cameras(layout, scene):
    cameras = visible_floor_entries(scene)
    if not cameras:
        return
    body = section(layout, 'floor_cameras', 'Floor Cameras', closed=False)
    if body is None:
        return
    selected = selected_floor(scene, cameras)
    index = cameras.index(selected)
    row = body.row(align=True)
    prev = row.row(align=True)
    prev.enabled = len(cameras) > 1
    prev.operator('gtaminimap.view_camera', text='', icon='TRIA_LEFT').floor_id = cameras[index - 1].floor_id
    row.menu('GTAMINIMAP_MT_floor_cameras', text=f'FloorID {selected.floor_id}')
    following = row.row(align=True)
    following.enabled = len(cameras) > 1
    following.operator('gtaminimap.view_camera', text='', icon='TRIA_RIGHT').floor_id = cameras[(index + 1) % len(cameras)].floor_id
    body.prop(selected, 'mode', expand=True)
    if selected.mode == 'MANUAL_Z':
        body.prop(selected, 'lower_z')
        body.prop(selected, 'upper_z')
        body.operator('gtaminimap.apply_floor_range').floor_id = selected.floor_id
    row = body.row(align=True)
    row.operator('gtaminimap.view_camera', icon='CAMERA_DATA').floor_id = selected.floor_id
    row.operator('gtaminimap.fit_camera', icon='FULLSCREEN_ENTER').floor_id = selected.floor_id
    preview = body.operator('gtaminimap.make_shot', text='Preview Minimap', icon='HIDE_OFF')
    preview.target = 'PREVIEW'
    preview.floor_id = selected.floor_id
    shot = body.operator('gtaminimap.make_shot', text='Export Current Floor SVG', icon='EXPORT')
    shot.target = 'FLOOR'
    shot.floor_id = selected.floor_id


def draw_settings(layout, prefs):
    body = section(layout, 'colors', 'Minimap Colors')
    if body is not None:
        body.prop(prefs, 'entity_color', text='Entity')
        body.prop(prefs, 'shell_color', text='Shell')
        body.prop(prefs, 'background_color', text='Walls')
        body.operator('gtaminimap.reset_colors', text='Reset Minimap Colors', icon='FILE_REFRESH')
    body = section(layout, 'paint', 'Custom Paint')
    if body is not None:
        body.prop(prefs, 'custom_paint_color', text='Color')
        body.prop(prefs, 'draw_on_top')
        body.operator('gtaminimap.apply_color_selected', icon='BRUSH_DATA')
    body = section(layout, 'export_settings', 'Export Settings')
    if body is not None:
        row = body.row()
        row.enabled = not prefs.manual_quality
        row.prop(prefs, 'shot_quality', text='Quality')
        body.prop(prefs, 'manual_quality')
        row = body.row()
        row.enabled = prefs.manual_quality
        row.prop(prefs, 'shot_resolution', text='Resolution')
        body.prop(prefs, 'background_enabled')
        if prefs.background_enabled:
            body.prop(prefs, 'background_mode', text='Mode')
            if prefs.background_mode == 'SHELL':
                body.prop(prefs, 'wall_thickness')
        body.prop(prefs, 'keep_source_svg')


class GTAMINIMAP_PT_panel(bpy.types.Panel):
    bl_label = "GTA Minimap Maker"
    bl_idname = "GTAMINIMAP_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'GTA Tools'

    def draw(self, context):
        layout = self.layout
        job = export_session.active
        if job is not None:
            layout.label(text=job.title)
            layout.label(text=job.stage)
            layout.progress(factor=job.fraction, type='BAR', text=f'{job.fraction:.0%}')
            layout.operator('gtaminimap.cancel_export', icon='CANCEL')
            return
        scene = context.scene
        layout.operator('gtaminimap.prepare_scene', icon='SCENE')
        layout.operator('gtaminimap.exit_minimap_mode', icon='LOOP_BACK')
        layout.separator()
        layout.prop(scene, 'mlo_name', text='MLO Name')
        draw_cameras(layout, scene)
        addon = context.preferences.addons.get(__package__)
        if addon:
            draw_settings(layout, addon.preferences)
        layout.separator()
        row = layout.row()
        row.enabled = bool(scene.mlo_name.strip())
        row.operator('gtaminimap.make_shot', text='Create GFX', icon='EXPORT').target = 'GFX'
        layout.operator('gtaminimap.make_shot', text='Export SVG Only', icon='EXPORT').target = 'SVG'
        row = layout.row(align=True)
        row.operator('gtaminimap.open_folder', icon='FILE_FOLDER')
        row.operator('gtaminimap.open_folder', text='', icon='FILE_IMAGE').sources = True


classes = (GTAMINIMAP_MT_floor_cameras, GTAMINIMAP_PT_panel)
