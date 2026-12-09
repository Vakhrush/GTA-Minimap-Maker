import bpy

from .floor_cameras import visible_floor_entries


class GTAMINIMAP_MT_floor_cameras(bpy.types.Menu):
    bl_label = 'Select Floor'

    def draw(self, context):
        for entry in visible_floor_entries(context.scene):
            operator = self.layout.operator('wm.context_set_int', text=f'FloorID {entry.floor_id}')
            operator.data_path = 'scene.gtaminimap_selected_floor'
            operator.value = entry.floor_id


class GTAMINIMAP_PT_panel(bpy.types.Panel):
    bl_label = "GTA Minimap Maker"
    bl_idname = "GTAMINIMAP_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'GTA Tools'

    def draw(self, context):
        layout = self.layout

        layout.operator('gtaminimap.prepare_scene', icon='SCENE')
        layout.operator('gtaminimap.exit_minimap_mode', icon='LOOP_BACK')

        # Preferences-based color quick settings (read-only here; main settings in Add-on Preferences)
        layout.separator()
        box = layout.box()
        box.label(text="Minimap Colors")
        prefs = context.preferences.addons.get(__package__)
        if prefs:
            p = prefs.preferences
            row = box.row()
            row.prop(p, 'entity_color', text='Entity')
            row = box.row()
            row.prop(p, 'shell_color', text='Shell')
            row = box.row()
            row.prop(p, 'background_color', text='Walls')
            layout.operator("gtaminimap.reset_colors", text="Reset Minimap Colors", icon='FILE_REFRESH')

            # separate custom paint into its own section (single label)
            layout.separator()
            cbox = layout.box()
            cbox.prop(p, 'custom_paint_color', text='Custom Paint')
            cbox.operator('gtaminimap.apply_color_selected', icon='BRUSH_DATA')
        else:
            box.label(text="Open Add-on Preferences to configure colors")

        # export settings
        layout.separator()
        layout.prop(context.scene, "mlo_name", text="MLO Name")

        scene = context.scene
        cameras = visible_floor_entries(scene)
        if cameras:
            header, body = layout.panel('gtaminimap_floor_cameras', default_closed=True)
            header.label(text=f'Floor Cameras ({len(cameras)})')
            if body is not None:
                selected = next((entry for entry in cameras if entry.floor_id == scene.gtaminimap_selected_floor),
                                cameras[0])
                body.menu('GTAMINIMAP_MT_floor_cameras', text=f'FloorID {selected.floor_id}')
                body.prop(selected, 'mode', expand=True)
                if selected.mode == 'MANUAL_Z':
                    body.prop(selected, 'lower_z')
                    body.prop(selected, 'upper_z')
                    body.operator('gtaminimap.apply_floor_range').floor_id = selected.floor_id

        # final step
        layout.separator()
        export_label = 'Create GFX' if context.scene.mlo_name.strip() else 'Export SVG Only'
        layout.operator('gtaminimap.make_shot', text=export_label, icon='EXPORT')


classes = (GTAMINIMAP_MT_floor_cameras, GTAMINIMAP_PT_panel)
