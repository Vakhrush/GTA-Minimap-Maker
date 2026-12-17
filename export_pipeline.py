"""Prepare an export, render each layer across floors and publish complete results."""

from pathlib import Path
import tempfile

import bpy

from . import export_session, gfx_builder, svg_builder, preview
from .camera_geometry import validate_export_camera
from .diagnostics import debug_enabled, debug_print
from .export_files import export_directory, publish_export, source_directory
from .export_layers import ExportLayers, ExportPerformance, paint_ids
from .floor_cameras import active_floor_cameras, export_floor_ids, floor_camera_name, validate_export_floors
from .png_mask import save_paint_masks, save_potrace_ready
from .preferences import COLOR_TOLERANCE, addon_preferences, export_colors, map_resolution
from .scene_state import temporary_render_settings


def render_layer(context, viewport, png_path, background=None):
    area, region, space = viewport
    render = context.scene.render
    shading = space.shading
    original_background = tuple(shading.background_color)
    try:
        render.filepath = str(png_path)
        render.image_settings.color_mode = 'RGBA'
        render.film_transparent = True
        if background is not None:
            shading.background_color = background

        with context.temp_override(window=context.window, area=area, region=region):
            result = bpy.ops.render.opengl(write_still=True)
        if result != {'FINISHED'}:
            raise RuntimeError(f"OpenGL render returned {result}")
        if not png_path.is_file() or png_path.stat().st_size == 0:
            raise RuntimeError("OpenGL did not write a PNG")
    finally:
        if background is not None:
            shading.background_color = original_background


def trace_batch(context, viewport, folder, layers, layer, groups, traced, prefs):
    png = folder / f'{layer}.png'
    paths = {key: folder / f'{key}.pbm' for key in groups or [layer]}
    background = (1.0, 0.0, 1.0) if layer == 'walls' else None
    measure = layers.performance.measure
    stage = 'OpenGL render'
    try:
        debug_print('render', f'[Render] Rendering {layer}: {png}')
        yield f'{layer.title()}: {stage}'
        # Restore technical colors before returning control to the modal UI.
        with measure(stage), paint_ids(context.scene, viewport[2], layers.render_objects(layer), groups):
            render_layer(context, viewport, png, background)
        stage = 'PNG to PBM'
        yield f'{layer.title()}: {stage}'
        if groups:
            found, size = save_paint_masks(png, paths, layers.performance)
        else:
            foreground, size = save_potrace_ready(
                png, paths[layer], layers.colors['walls'], transparency_background=background,
                performance=layers.performance)
            found = {layer} if foreground else set()
        sources = {key: path for key, path in paths.items() if key in found}
        stage = 'Potrace'
        with measure(stage):
            yield from svg_builder.vectorize(sources, getattr(prefs, 'parallel_vectorization', False))
        for key, pbm in sources.items():
            svg = pbm.with_suffix('.svg')
            stage = 'Potrace SVG validation'
            with measure('SVG assembly'):
                result = svg_builder.read_trace(svg, layers.colors[key],
                                                key == 'shell' and getattr(prefs, 'square_corners', True))
                if result is not None:
                    traced[key] = result
        return size
    except Exception as exc:
        raise RuntimeError(f'{layer} layer ({stage}): {exc}') from exc


def export_floors(context, prefs, work_dir, viewport, cameras, background_slot, layers, render_end):
    """Switch object visibility once per layer. Only vector groups survive between passes."""
    space = viewport[2]
    previous_gizmo, previous_overlays = space.show_gizmo, space.overlay.show_overlays
    count = len(cameras)
    traced = {floor_id: {} for floor_id, *_ in cameras}
    sizes = {}
    total = count * (len(layers.batches) + 1)
    try:
        space.show_gizmo = space.overlay.show_overlays = False
        for batch, (layer, groups) in enumerate(layers.batches):
            layers.switch(layer)
            for index, (floor_id, camera, _, _) in enumerate(cameras):
                step = batch * count + index
                yield export_session.Phase(
                    f'{layer.title()}  |  Floor {index + 1} of {count}  |  FloorID {floor_id}',
                    render_end * step / total, render_end * (step + 1) / total, 2 + max(1, len(groups)))
                try:
                    context.scene.camera = camera
                    if getattr(space, 'use_local_camera', False):
                        space.camera = camera
                    with tempfile.TemporaryDirectory(dir=work_dir, ignore_cleanup_errors=True) as tmp:
                        sizes[floor_id] = yield from trace_batch(
                            context, viewport, Path(tmp), layers, layer, groups, traced[floor_id], prefs)
                except Exception as exc:
                    raise RuntimeError(f'FloorID {floor_id}: {exc}') from exc

        yield export_session.Phase('Assembling SVG', render_end * (total - count) / total, render_end, count)
        for index, (floor_id, camera, svg_index, _) in enumerate(cameras):
            yield f'FloorID {floor_id}'
            try:
                with layers.performance.measure('SVG assembly'):
                    svg_builder.assemble_floor(
                        traced.pop(floor_id), layers.order, sizes.get(floor_id), prefs, layers.colors['walls'],
                        work_dir / f'{svg_index}.svg', background_slot and index == 0,
                        camera.data.ortho_scale if camera else None)
            except Exception as exc:
                raise RuntimeError(f'FloorID {floor_id}: {exc}') from exc
    finally:
        space.show_gizmo = previous_gizmo
        space.overlay.show_overlays = previous_overlays


def workload_warning(context, target):
    """Estimate work before launching any renders or external processes."""
    prefs = addon_preferences(context)
    if not prefs or not prefs.show_workload_warning or not context.area or context.area.type != 'VIEW_3D':
        return None
    count = 1 if target in {'FLOOR', 'PREVIEW'} else len(export_floor_ids(context.scene))
    if not count:
        return None
    layers = ExportLayers(context, context.space_data, export_colors(prefs),
                          ExportPerformance(False), prefs.color_tolerance)
    colors = len(layers.order) - 3
    renders = count * len(layers.batches)
    traces = count * sum(max(1, len(groups)) for _, groups in layers.batches)
    size = round(map_resolution(prefs) * context.scene.render.resolution_percentage / 100)
    if colors >= 24 or traces >= 80 or size >= 8192 or renders * size**2 >= 256 * 1024**2:
        return (f'{count} floor(s), {size} x {size} px, {colors} paint colors',
                f'Up to {renders} renders and {traces} vectorizations')
    return None


def export_steps(self, context):
    scene = context.scene
    prefs = addon_preferences(context)
    target = getattr(self, 'target', 'AUTO')
    name = scene.mlo_name.strip()
    if target == 'GFX' and not name:
        self.report({'WARNING'}, 'Set MLO Name before creating a GFX.')
        return {'CANCELLED'}
    mlo_name = name if target in {'AUTO', 'GFX'} else ''
    expected_ids = export_floor_ids(scene)
    floor_cameras = active_floor_cameras(scene, expected_ids)
    preview_only = target == 'PREVIEW'
    single = target in {'FLOOR', 'PREVIEW'}
    if single:
        floor_cameras = [item for item in floor_cameras if item[0] == self.floor_id]
    found_ids = {floor_id for floor_id, _, _, _ in floor_cameras}
    requested_ids = [self.floor_id] if single else expected_ids
    missing_ids = [str(floor_id) for floor_id in requested_ids if floor_id not in found_ids]
    if missing_ids:
        self.report({'WARNING'}, f"Missing minimap cameras for FloorID {', '.join(missing_ids)}. Run Refresh Minimap Mode.")
        return {'CANCELLED'}
    if not floor_cameras:
        self.report({'WARNING'}, 'No floors are ready to export. Run Refresh Minimap Mode.')
        return {'CANCELLED'}

    try:
        validate_export_floors(scene, expected_ids)
    except ValueError as exc:
        self.report({'WARNING'}, str(exc))
        return {'CANCELLED'}
    depsgraph = context.evaluated_depsgraph_get()
    for floor_id, camera, _, _ in floor_cameras:
        try:
            validate_export_camera(camera.evaluated_get(depsgraph))
        except ValueError as exc:
            self.report({'WARNING'}, f'FloorID {floor_id} ({camera.name}): {exc}')
            return {'CANCELLED'}

    screen = context.screen
    area = context.area
    if area is None or area.type != 'VIEW_3D':
        area = next((area for area in screen.areas if area.type == 'VIEW_3D'), None) if screen else None
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
    space = area.spaces.active if area else None
    if region is None or space.region_3d is None or space.region_3d.view_perspective != 'CAMERA':
        self.report({'WARNING'}, "Enable Toggle Camera View before making a shot.")
        return {'CANCELLED'}
    if space.shading.type != 'SOLID':
        self.report({'WARNING'}, "Switch the 3D viewport to Solid shading before exporting.")
        return {'CANCELLED'}
    viewport = area, region, space

    has_basement = -1 in expected_ids
    try:
        target_dir = Path(bpy.app.tempdir) if preview_only else export_directory(prefs)
        if not svg_builder.POTRACE.is_file() or not svg_builder.POTRACE.stat().st_size:
            raise ValueError(f'Potrace is missing or empty: {svg_builder.POTRACE}. Restore potrace.exe in the add-on folder.')
        if not preview_only:
            source_dir = source_directory(target_dir, name or scene.gtaminimap_last_camera_mlo)
        if mlo_name:
            gfx_builder.ffdec_path(prefs)
    except (OSError, ValueError) as exc:
        self.report({'ERROR'}, str(exc))
        return {'CANCELLED'}

    yield export_session.Phase('Exporting minimap', 0, 0.02, 1)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        export_workspace = tempfile.TemporaryDirectory(prefix='.minimap_', dir=target_dir, ignore_cleanup_errors=True)
    except OSError as exc:
        self.report({'ERROR'}, f'Cannot write to the export folder {target_dir}. {exc.strerror or exc}')
        return {'CANCELLED'}

    performance = ExportPerformance(debug_enabled('performance'))
    resolution = map_resolution(prefs)
    if performance.enabled:
        print(f'[Performance] Floors: {len(floor_cameras)}, resolution: {resolution} x {resolution} '
              f'at {scene.render.resolution_percentage}%')
    try:
        with export_workspace as folder:
            work_dir = Path(folder)
            render_end = 0.75 if mlo_name else 0.98
            tolerance = getattr(prefs, 'color_tolerance', COLOR_TOLERANCE)
            with (temporary_render_settings(scene, resolution, space),
                  ExportLayers(context, space, export_colors(prefs), performance, tolerance) as layers):
                yield from export_floors(context, prefs, work_dir, viewport, floor_cameras,
                                         bool(mlo_name) and not has_basement, layers, render_end)

            if preview_only:
                yield export_session.Phase('Opening preview', 0.98, 1.0, 1)
                floor_id, _, svg_index, _ = floor_cameras[0]
                preview.show(work_dir / f'{svg_index}.svg', name, floor_id)
                return {'FINISHED'}

            floor_data = [(shape, camera.data.ortho_scale, camera) for _, camera, _, shape in floor_cameras]
            floor_svgs = [work_dir / f'{svg_index}.svg' for _, _, svg_index, _ in floor_cameras]
            outputs = []
            removals = []
            if mlo_name:
                try:
                    yield export_session.Phase('Building GFX', render_end, 0.98, 3)
                    yield from gfx_builder.gfx_steps(work_dir, mlo_name, floor_data, output_dir=work_dir, performance=performance)
                except Exception as exc:
                    raise RuntimeError(f'GFX export failed: {exc}') from exc
                outputs.append(work_dir / f"int{gfx_builder.joaat(mlo_name)}.gfx")
            if not mlo_name or getattr(prefs, 'keep_source_svg', True):
                outputs.extend(floor_svgs)
            else:
                removals.extend(svg.name for svg in floor_svgs)
            yield export_session.Phase('Saving minimap', 0.98, 1.0, 1)
            with performance.measure('Publication'):
                publish_export(target_dir, source_dir, outputs, removals)
    except Exception as exc:
        self.report({'ERROR'}, f'Minimap export failed: {exc}')
        return {'CANCELLED'}
    finally:
        performance.report()

    # Previous versions could leave composite PNG previews in the output.
    if mlo_name:
        for floor_id, _, _, _ in floor_cameras:
            camera_suffix = floor_camera_name(floor_id).removeprefix('MinimapCam_')
            filename = f"minimap_{camera_suffix}_{mlo_name}.png"
            if Path(filename).name == filename:
                try:
                    (target_dir / filename).unlink(missing_ok=True)
                except OSError as exc:
                    self.report({'WARNING'}, f'Could not remove old preview {filename}: {exc}')
    return {'FINISHED'}
