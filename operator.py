"""Blender operators for camera control, preview, painting and export."""

from functools import partial

import bpy

from . import export_session, palette
from .export_layers import rgb8
from .camera_geometry import fit_camera, temporary_mlo_visibility
from .diagnostics import debug_enabled, debug_print
from .export_files import export_directory, source_directory
from .export_pipeline import export_steps, workload_warning
from .external_tools import complete
from .floor_cameras import (
    active_floor_cameras, camera_setup_message, detect_floor_ids, floor_entries,
    linked_camera, prepare_floor_cameras, visible_floor_entries,
)
from .floor_geometry import apply_floor_range, detect_floor_bounds
from .preferences import addon_preferences, export_colors, map_resolution
from .scene_state import active_preview, begin_preview, end_preview
from .scene_visibility import hide_mlo_doors, hide_collisions


def get_object_hierarchy(root_object):
    """Return a flat list of the root object and all its recursive children."""
    if root_object is None:
        return []
    return [root_object, *root_object.children_recursive]


class GTAMINIMAP_OT_view_camera(bpy.types.Operator):
    """Select this FloorID and enter Camera View in the current viewport"""
    bl_idname = 'gtaminimap.view_camera'
    bl_label = 'View Camera'
    floor_id: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        scene = context.scene
        space = context.space_data
        if not space or space.type != 'VIEW_3D':
            space = next((a.spaces.active for a in context.screen.areas if a.type == 'VIEW_3D'), None)
        entry = next((e for e in visible_floor_entries(scene) if e.floor_id == self.floor_id), None)
        if entry is None or space is None or space.region_3d is None:
            self.report({'WARNING'}, 'A linked floor camera and 3D viewport are required.')
            return {'CANCELLED'}
        scene.gtaminimap_selected_floor = self.floor_id
        scene.camera = entry.camera
        if space.use_local_camera:
            space.camera = entry.camera
        space.region_3d.view_perspective = 'CAMERA'
        return {'FINISHED'}


class GTAMINIMAP_OT_fit_camera(bpy.types.Operator):
    """Fit X/Y and orthographic scale to the selected floor without changing Z or clipping"""
    bl_idname = 'gtaminimap.fit_camera'
    bl_label = 'Fit Camera'
    bl_options = {'UNDO'}
    floor_id: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        scene = context.scene
        entry = next((e for e in visible_floor_entries(scene) if e.floor_id == self.floor_id), None)
        if entry is None:
            self.report({'WARNING'}, 'Run Refresh Minimap Mode to link the selected camera.')
            return {'CANCELLED'}
        prefs = addon_preferences(context)
        render = scene.render
        old_size = render.resolution_x, render.resolution_y
        try:
            render.resolution_x = render.resolution_y = map_resolution(prefs)
            context.view_layer.update()
            fit_camera(context, entry.camera, margin=getattr(prefs, 'ortho_scale_margin', 1.0))
        except (RuntimeError, ValueError) as exc:
            self.report({'WARNING'}, f'FloorID {self.floor_id}: {exc}')
            return {'CANCELLED'}
        finally:
            render.resolution_x, render.resolution_y = old_size
        return {'FINISHED'}


class GTAMINIMAP_OT_open_folder(bpy.types.Operator):
    """Open the export folder or this interior's numbered SVG sources"""
    bl_idname = 'gtaminimap.open_folder'
    bl_label = 'Open Export Folder'
    sources: bpy.props.BoolProperty(default=False, options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return 'Open the current MLO source SVG folder' if properties.sources else 'Open the project export folder'

    def execute(self, context):
        try:
            path = export_directory(addon_preferences(context))
            if self.sources:
                scene = context.scene
                path = source_directory(path, scene.mlo_name.strip() or scene.gtaminimap_last_camera_mlo)
            if not path.is_dir():
                self.report({'WARNING'}, f'No export folder yet. Export files first: {path}')
                return {'CANCELLED'}
            return bpy.ops.wm.path_open(filepath=str(path))
        except (ValueError, OSError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class GTAMINIMAP_OT_apply_floor_range(bpy.types.Operator):
    bl_idname = 'gtaminimap.apply_floor_range'
    bl_label = 'Apply Z Range'
    bl_description = 'Set the selected floor camera to the saved visible Z range'
    bl_options = {'REGISTER', 'UNDO'}

    floor_id: bpy.props.IntProperty(options={'HIDDEN'})

    def execute(self, context):
        scene = context.scene
        entry = next((entry for entry in floor_entries(scene) if entry.floor_id == self.floor_id), None)
        camera = linked_camera(scene, entry) if entry is not None else None
        if camera is None or entry.mode != 'MANUAL_Z':
            self.report({'WARNING'}, 'Select a linked floor camera in Manual Z mode.')
            return {'CANCELLED'}
        try:
            context.view_layer.update()
            apply_floor_range(context, camera, entry.lower_z, entry.upper_z, manual=True)
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, f'FloorID {entry.floor_id}. {exc}')
            return {'CANCELLED'}
        return {'FINISHED'}


class GTAMINIMAP_OT_prepare_scene(bpy.types.Operator):
    """Refresh Minimap Mode"""
    bl_idname = "gtaminimap.prepare_scene"
    bl_label = "Refresh Minimap Mode"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        preview = begin_preview(context.scene)
        try:
            return self.prepare_scene(context, preview)
        except Exception as exc:
            end_preview(context.scene)
            self.report({'ERROR'}, f'Minimap setup failed: {exc}')
            return {'CANCELLED'}

    def prepare_scene(self, context, preview):
        floor_ids, warning = detect_floor_ids(context.scene)
        if warning:
            self.report({'WARNING'}, warning + ' Number of floors: 1.')

        floor_settings = prepare_floor_cameras(context.scene, floor_ids)
        context.scene.camera = next((entry.camera for entry in floor_settings if entry.floor_id == 0),
                                    floor_settings[0].camera)
        context.scene.gtaminimap_selected_floor = next(e.floor_id for e in floor_settings if e.camera == context.scene.camera)

        # Fit against the same output dimensions used by Refresh and export.
        prefs = addon_preferences(context)
        shot_res = map_resolution(prefs)

        context.scene.render.resolution_x = shot_res
        context.scene.render.resolution_y = shot_res

        height_warnings = []
        floor_bounds = {}
        failed_ranges = set()
        log_scene = partial(debug_print, "scene")
        log_floor_detection = partial(debug_print, "floor_detection")
        height_offset = getattr(prefs, 'camera_height_offset', 10.0)
        context.view_layer.update()
        if not warning and any(entry.mode == 'AUTO' for entry in floor_settings):
            try:
                with temporary_mlo_visibility(context, log_scene):
                    floor_bounds, height_warnings = detect_floor_bounds(
                        context, floor_ids, log_floor_detection, height_offset)
            except Exception as exc:
                height_warnings.append("Automatic camera height setup could not be completed. Check the MLO collision mesh.")
                log_floor_detection(f"[Minimap heights] Analysis error: {exc}")

        for entry in floor_settings:
            floor_id = entry.floor_id
            manual = entry.mode == 'MANUAL_Z'
            bounds = (entry.lower_z, entry.upper_z) if manual else floor_bounds.get(floor_id)
            if bounds is None:
                continue
            try:
                apply_floor_range(context, entry.camera, *bounds, manual=manual, height_offset=height_offset,
                                  margin=getattr(prefs, 'camera_clipping_margin', 1.0))
                floor_bounds[floor_id] = bounds
            except (ValueError, RuntimeError) as exc:
                failed_ranges.add(floor_id)
                height_warnings.append(f"FloorID {floor_id}: camera range unchanged: {exc}.")

        if not warning:
            # If no automatic height was found, retain the camera's existing range for framing.
            for entry in floor_settings:
                floor_id = entry.floor_id
                if floor_id in failed_ranges:
                    continue
                try:
                    fit_camera(context, entry.camera, margin=getattr(prefs, 'ortho_scale_margin', 1.0))
                    context.view_layer.update()
                except Exception as exc:
                    height_warnings.append(f"FloorID {floor_id}: camera X/Y and scale unchanged: {exc}.")
        for message in height_warnings:
            self.report({'WARNING'}, f"Number of floors: {len(floor_ids)}. {message}")

        colors = export_colors(prefs)
        preview.apply_shading(context.screen, colors['walls'][:3])

        if prefs is not None:
            preview.auto_roles.clear()
            for ytyp in getattr(context.scene, 'ytyps', ()):
                for archetype in ytyp.archetypes:
                    for entity in getattr(archetype, 'entities', ()):
                        hierarchy = get_object_hierarchy(entity.linked_object)
                        role = 'shell' if any('shell' in obj.name.lower() for obj in hierarchy) else 'entity'
                        for obj in hierarchy:
                            if obj.type in ('MESH', 'CURVE', 'SURFACE', 'META', 'EMPTY'):
                                try:
                                    if '_gtaminimap_paint' not in obj:
                                        preview.set_color(obj, colors[role])
                                        preview.auto_roles[obj] = role
                                except (RuntimeError, AttributeError) as exc:
                                    log_scene(f"[Minimap] Could not color {obj.name}: {exc}")

        # Loose helper meshes are not part of the Sollumz hierarchy.
        for obj in context.scene.objects:
            if '_gtaminimap_paint' in obj and obj.is_editable:
                preview.set_color(obj, palette.resolve_paint(obj, prefs, colors))

        if debug_enabled("camera"):
            cameras = active_floor_cameras(context.scene, floor_ids)
            context.view_layer.update()
            for floor_id, camera, _, _ in cameras:
                debug_print("camera", camera_setup_message(floor_id, camera, floor_bounds.get(floor_id)))
        if not warning and not height_warnings:
            self.report({'INFO'}, f'Number of floors: {len(floor_ids)}')
        hide_doors = getattr(prefs, 'hide_doors', True)
        auto_hide_collisions = getattr(prefs, 'auto_hide_collisions', True)
        if hide_doors or auto_hide_collisions:
            with preview.track_visibility(context.view_layer):
                if hide_doors:
                    try:
                        for message in hide_mlo_doors(context, log_scene):
                            self.report({'WARNING'}, message)
                    except Exception as exc:
                        self.report({'WARNING'}, f'Doors could not be hidden: {exc}')
                # Keep collision hiding after camera fitting and doors.
                if auto_hide_collisions:
                    message = hide_collisions(log_scene)
                    if message:
                        self.report({'WARNING'}, message)
        return {'FINISHED'}


class GTAMINIMAP_OT_make_shot(bpy.types.Operator):
    """Export the prepared minimap"""
    bl_idname = "gtaminimap.make_shot"
    bl_label = "Make Shot"
    target: bpy.props.EnumProperty(items=(
        ('AUTO', 'Automatic', 'Use GFX when MLO Name is set'),
        ('GFX', 'Create GFX', 'Build the minimap for all floors'),
        ('SVG', 'Export SVG Only', 'Save all floor SVGs without running JPEXS'),
        ('PREVIEW', 'Preview Minimap', 'Preview the current floor without publishing files'),
        ('FLOOR', 'Export Current Floor SVG', 'Save only the selected floor SVG')),
        default='AUTO', options={'HIDDEN', 'SKIP_SAVE'})
    floor_id: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return {
            'GFX': 'Create a GFX for all floors using MLO Name and JPEXS',
            'SVG': 'Export all numbered SVGs without changing MLO Name or running JPEXS',
            'PREVIEW': 'Open the finished floor SVG in a local browser tab without running JPEXS',
            'FLOOR': 'Export this floor only. Other floor SVGs and GFX files stay unchanged',
        }.get(properties.target, 'Export the prepared minimap')

    def invoke(self, context, event):
        if export_session.active is None:
            self._warning = workload_warning(context, self.target)
            if self._warning:
                return context.window_manager.invoke_props_dialog(
                    self, width=420, title='This may take a long time', confirm_text='Continue')
        return export_session.begin(self, context, export_steps(self, context))

    def draw(self, context):
        for line in getattr(self, '_warning', ()) or ():
            self.layout.label(text=line)
        self.layout.label(text='Continue or reduce resolution / number of colors.', icon='INFO')
        prefs = addon_preferences(context)
        if prefs:
            self.layout.prop(prefs, 'show_workload_warning', text="Don't show this again", invert_checkbox=True)

    def modal(self, context, event):
        return export_session.modal(self, context, event)

    def cancel(self, context):
        if getattr(self, '_job', None) is export_session.active:
            export_session.stop_export()

    def execute(self, context):
        if export_session.active is not None:
            self.report({'WARNING'}, 'An export is already running.')
            return {'CANCELLED'}
        if getattr(self, '_warning', None):
            return export_session.begin(self, context, export_steps(self, context))
        return complete(export_steps(self, context))


class GTAMINIMAP_OT_exit_minimap_mode(bpy.types.Operator):
    """Restore the settings saved before Refresh Minimap Mode"""
    bl_idname = "gtaminimap.exit_minimap_mode"
    bl_label = "Exit Minimap Mode"
    bl_options = {'REGISTER'}

    def execute(self, context):
        if not end_preview(context.scene):
            self.report({'WARNING'}, "No minimap preview state found.")
            return {'CANCELLED'}
        self.report({'INFO'}, "Minimap mode disabled.")
        return {'FINISHED'}


class GTAMINIMAP_OT_apply_color_selected(bpy.types.Operator):
    """Apply custom paint color to selected mesh objects"""
    bl_idname = "gtaminimap.apply_color_selected"
    bl_label = "Apply Color To Selected Meshes"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        prefs = addon_preferences(context)
        if prefs is None:
            self.report({'ERROR'}, "Addon preferences not found.")
            return {'CANCELLED'}

        color = tuple(prefs.custom_paint_color)
        colors = export_colors(prefs)
        role = palette.match(color, colors, prefs.color_tolerance) if prefs.sync_palette else None
        if role:
            color = colors[role]

        selected = context.selected_objects
        mesh_objs = [o for o in selected if getattr(o, 'type', None) == 'MESH']

        if not mesh_objs:
            self.report({'WARNING'}, "Please select one or more mesh objects.")
            return {'CANCELLED'}

        preview = active_preview(context.scene)
        applied = 0
        for obj in mesh_objs:
            try:
                debug_print("render", f"[Render] Custom paint for {obj.name}: applied={color}")
                if preview is None:
                    obj.color = color
                else:
                    preview.set_color(obj, color)
                obj['_gtaminimap_paint'] = color
                obj['_gtaminimap_palette'] = role or ''
                obj['_gtaminimap_draw_on_top'] = prefs.draw_on_top
                applied += 1
            except (TypeError, RuntimeError, AttributeError) as exc:
                self.report({'WARNING'}, f"Could not paint {obj.name}: {exc}")
        if not applied:
            return {'CANCELLED'}
        self.report({'INFO'}, f"Applied custom paint color to {applied} mesh object(s).")
        return {'FINISHED'}


class GTAMINIMAP_OT_reset_colors(bpy.types.Operator):
    """Reset Minimap Colors"""
    bl_idname = "gtaminimap.reset_colors"
    bl_label = "Reset Minimap Colors"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        prefs = addon_preferences(context)
        if prefs is None:
            self.report({'ERROR'}, "Addon preferences not found.")
            return {'CANCELLED'}
        for key in ('entity_color', 'shell_color', 'background_color'):
            prefs.property_unset(key)

        palette.sync_colors(prefs, context)
        self.report({'INFO'}, "Minimap colors reset.")
        return {'FINISHED'}


class SelectMinimapMeshes:
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.area and context.area.type == 'VIEW_3D'

    def execute(self, context):
        prefs = addon_preferences(context)
        colors = export_colors(prefs)
        active = context.active_object
        if self.mode == 'same' and (active is None or active.type != 'MESH'):
            self.report({'WARNING'}, 'Select a reference mesh first.')
            return {'CANCELLED'}
        def matches(obj):
            if self.mode == 'same':
                return max(abs(a-b) for a, b in zip(rgb8(obj.color), rgb8(active.color))) <= prefs.color_tolerance
            if self.mode == 'overlay':
                return obj.get('_gtaminimap_draw_on_top', False)
            if self.mode == 'painted':
                return '_gtaminimap_paint' in obj
            return ('_gtaminimap_paint' not in obj and
                    palette.match(obj.color, colors, prefs.color_tolerance) is None)

        result = [obj for obj in context.selectable_objects if obj.type == 'MESH' and matches(obj)]
        if not result:
            self.report({'INFO'}, 'No matching selectable meshes.')
            return {'CANCELLED'}
        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in result:
            obj.select_set(True)
        context.view_layer.objects.active = active if active in result else result[0]
        self.report({'INFO'}, f'Selected {len(result)} mesh(es).')
        return {'FINISHED'}


class GTAMINIMAP_OT_select_same(SelectMinimapMeshes, bpy.types.Operator):
    bl_idname = 'gtaminimap.select_same'
    bl_label = 'Select Same Minimap Color'
    mode = 'same'


class GTAMINIMAP_OT_select_top(SelectMinimapMeshes, bpy.types.Operator):
    bl_idname = 'gtaminimap.select_top'
    bl_label = 'Select Draw On Top'
    mode = 'overlay'


class GTAMINIMAP_OT_select_painted(SelectMinimapMeshes, bpy.types.Operator):
    bl_idname = 'gtaminimap.select_painted'
    bl_label = 'Select Custom Painted'
    mode = 'painted'


class GTAMINIMAP_OT_select_unassigned(SelectMinimapMeshes, bpy.types.Operator):
    bl_idname = 'gtaminimap.select_unassigned'
    bl_label = 'Select Unassigned Objects'
    mode = 'unassigned'


classes = (
    GTAMINIMAP_OT_select_same,
    GTAMINIMAP_OT_select_top,
    GTAMINIMAP_OT_select_painted,
    GTAMINIMAP_OT_select_unassigned,
    GTAMINIMAP_OT_view_camera,
    GTAMINIMAP_OT_fit_camera,
    GTAMINIMAP_OT_open_folder,
    GTAMINIMAP_OT_prepare_scene,
    GTAMINIMAP_OT_apply_floor_range,
    GTAMINIMAP_OT_make_shot,
    GTAMINIMAP_OT_apply_color_selected,
    GTAMINIMAP_OT_exit_minimap_mode,
    GTAMINIMAP_OT_reset_colors,
)
