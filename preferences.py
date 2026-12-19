import bpy

ENTITY_COLOR = (0.158961, 0.158961, 0.158961, 1.0)
SHELL_COLOR = (0.302126, 0.302126, 0.302126, 1.0)
WALLS_COLOR = (0.051269, 0.051269, 0.051269, 1.0)
COLOR_TOLERANCE = 3
QUALITY_RESOLUTIONS = {'LOW': 1024, 'MEDIUM': 2048, 'HIGH': 4096, 'ULTRA': 8192}


def addon_preferences(context):
    entry = context.preferences.addons.get(__package__)
    return entry.preferences if entry else None


def export_colors(prefs):
    return {
        'walls': tuple(getattr(prefs, 'background_color', WALLS_COLOR)),
        'shell': tuple(getattr(prefs, 'shell_color', SHELL_COLOR)),
        'entity': tuple(getattr(prefs, 'entity_color', ENTITY_COLOR)),
    }


def migrate_preferences(prefs):
    if prefs is None or getattr(prefs, 'settings_version', 0) >= 2:
        return
    if not prefs.is_property_set('manual_quality'):
        prefs.manual_quality = prefs.shot_resolution != QUALITY_RESOLUTIONS.get(prefs.shot_quality, 2048)
    legacy = prefs.is_property_set('show_background') or prefs.is_property_set('auto_walls_from_shell')
    if not prefs.is_property_set('background_enabled') and legacy:
        prefs.background_enabled = prefs.show_background or prefs.auto_walls_from_shell
    if not prefs.is_property_set('background_mode'):
        prefs.background_mode = ('FILL' if legacy and prefs.show_background
                                 and not prefs.auto_walls_from_shell else 'SHELL')
    prefs.settings_version = 2


def background_options(prefs):
    """Return (fill, shell walls), never enabling both."""
    if prefs is None:
        return False, True
    migrate_preferences(prefs)
    if not prefs.background_enabled:
        return False, False
    return prefs.background_mode == 'FILL', prefs.background_mode == 'SHELL'


def map_resolution(prefs):
    if prefs is None:
        return 2048
    migrate_preferences(prefs)
    return max(1024, int(prefs.shot_resolution if prefs.manual_quality else
                         QUALITY_RESOLUTIONS.get(prefs.shot_quality, 2048)))


def update_shot_quality(self, context):
    if not self.manual_quality:
        self.shot_resolution = QUALITY_RESOLUTIONS.get(self.shot_quality, 2048)


POTRACE_FIELDS = ('potrace_turdsize', 'potrace_alphamax', 'potrace_opticurve',
                  'potrace_opttolerance', 'potrace_turnpolicy')


def potrace_options(prefs):
    args = ['--alphamax', str(round(getattr(prefs, 'potrace_alphamax', 1.0), 6)),
            '--opttolerance', str(round(getattr(prefs, 'potrace_opttolerance', 2.0), 6)),
            '--turdsize', str(getattr(prefs, 'potrace_turdsize', 20))]
    if not getattr(prefs, 'potrace_opticurve', True):
        args.append('--longcurve')
    policy = getattr(prefs, 'potrace_turnpolicy', 'minority')
    if policy != 'minority':
        args.extend(['--turnpolicy', policy])
    return args


class GTAMINIMAP_OT_reset_potrace(bpy.types.Operator):
    bl_idname = 'gtaminimap.reset_potrace'
    bl_label = 'Reset Potrace Settings'

    def execute(self, context):
        prefs = context.preferences.addons[__package__].preferences
        for field in POTRACE_FIELDS:
            prefs.property_unset(field)
        return {'FINISHED'}


def palette_updated(self, context):
    from .palette import sync_colors
    sync_colors(self, context)


def draw_palette(layout, prefs):
    layout.prop(prefs, 'entity_color', text='Entity')
    layout.prop(prefs, 'shell_color', text='Shell')
    layout.prop(prefs, 'background_color', text='Walls')


def draw_custom_paint(layout, prefs):
    layout.label(text='Custom Paint')
    row = layout.row()
    row.label(text='Color')
    right = row.row()
    right.alignment = 'RIGHT'
    right.prop(prefs, 'draw_on_top')
    layout.prop(prefs, 'custom_paint_color', text='')


GITHUB_URL = 'https://github.com/Vakhrush/GTA-Minimap-Maker'


class GTAMINIMAP_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    tab: bpy.props.EnumProperty(items=[
        ('GENERAL', 'General', ''),
        ('COLORS', 'Minimap Colors', ''),
        ('POTRACE', 'Potrace', ''),
        ('ADVANCED', 'Advanced', ''),
        ('THANKS', 'Thanks!', ''),
    ], options={'SKIP_SAVE'})
    hide_export_settings: bpy.props.BoolProperty(
        name='Hide Export Settings in Panel', default=False)
    color_tolerance: bpy.props.IntProperty(
        name='Color Tolerance', default=COLOR_TOLERANCE, min=0, max=255,
        description='Maximum difference per sRGB channel. Zero matches exact 8-bit colors')
    sync_palette: bpy.props.BoolProperty(
        name='Sync Painted Colors With Palette', default=True, update=palette_updated,
        description='Keep paint matching Shell, Entity or Walls linked when changing the palette')
    draw_on_top: bpy.props.BoolProperty(
        name='Draw On Top', default=False,
        description='Apply paint above all regular layers, even with a Shell, Entity or Walls color')
    parallel_vectorization: bpy.props.BoolProperty(
        name="Parallel Vectorization", default=True,
        description="Trace up to four color masks at once. Single masks run as usual")
    potrace_turdsize: bpy.props.IntProperty(name='Turd Size', default=20, min=0,
        description='Suppress speckles up to this area in pixels')
    potrace_alphamax: bpy.props.FloatProperty(name='Alpha Max', default=1.0, min=0, max=1.334, precision=3,
        description='Corner smoothing threshold. Zero keeps polygon corners')
    potrace_opticurve: bpy.props.BoolProperty(name='Optimize Curves', default=True)
    potrace_opttolerance: bpy.props.FloatProperty(name='Optimization Tolerance', default=2.0, min=0, precision=3,
        description='Higher values allow more curve simplification')
    potrace_turnpolicy: bpy.props.EnumProperty(name='Turn Policy', default='minority',
        description='How to resolve ambiguous pixel junctions',
        items=[(key, key.title(), '') for key in ('minority', 'majority', 'black', 'white', 'left', 'right', 'random')])

    settings_version: bpy.props.IntProperty(default=0, options={'HIDDEN'})
    manual_quality: bpy.props.BoolProperty(name="Manual", default=False, update=update_shot_quality)
    background_enabled: bpy.props.BoolProperty(name="Background", default=True)
    background_mode: bpy.props.EnumProperty(
        name="Background Mode",
        items=[('SHELL', 'Automatically Create Walls from Shell', 'Add the existing shell contour walls', 0),
               ('FILL', 'Fill Background', 'Include the existing solid background layer', 1)],
        default='SHELL'
    )
    background_expanded: bpy.props.BoolProperty(name="Background", default=True)
    ortho_scale_margin: bpy.props.FloatProperty(
        name="Orthographic Scale Margin", subtype='PERCENTAGE', default=1.0, min=0.0, max=100.0)
    camera_clipping_margin: bpy.props.FloatProperty(
        name="Camera Clipping Margin", subtype='PERCENTAGE', default=1.0, min=0.0, max=100.0)
    camera_height_offset: bpy.props.FloatProperty(
        name="Camera Height Offset", subtype='PERCENTAGE', default=10.0, min=0.1, max=99.0)
    auto_hide_collisions: bpy.props.BoolProperty(name="Automatically Hide Collisions", default=True)
    hide_doors: bpy.props.BoolProperty(name="Hide doors", default=True)

    show_workload_warning: bpy.props.BoolProperty(
        name="Show Long Export Warning", default=True,
        description="Ask for confirmation before demanding previews and exports")
    keep_source_svg: bpy.props.BoolProperty(
        name="Keep Source SVG Files",
        description="Keep numbered SVG files in Sources/<MLO Name> after a successful GFX export",
        default=True
    )

    debug_info: bpy.props.BoolProperty(
        name="Debug Info",
        description="Print the selected minimap diagnostics to the system console",
        default=False
    )
    debug_scene: bpy.props.BoolProperty(
        name="Scene & Floor IDs", default=True,
        description="Log the MLO, rooms, FloorIDs, camera selection and visibility changes")
    debug_camera: bpy.props.BoolProperty(
        name="Camera Setup", default=True,
        description="Log one summary per floor with camera position, clipping and orthographic scale")
    debug_floor_detection: bpy.props.BoolProperty(
        name="Floor Detection Details", default=False,
        description="Log collision surfaces, floor and ceiling candidates, and how floor limits were chosen")
    debug_render: bpy.props.BoolProperty(
        name="Render Layers", default=False,
        description="Log layer renders, PNG processing and custom paint colors")
    debug_svg: bpy.props.BoolProperty(
        name="Potrace & SVG", default=False,
        description="Log mask preparation, Potrace output, SVG processing and intermediate files")
    debug_gfx: bpy.props.BoolProperty(
        name="GFX & FFDec", default=True,
        description="Log GFX placement, FFDec output and the saved GFX path")
    debug_performance: bpy.props.BoolProperty(
        name="Performance", default=False,
        description="Log export stage timings, object counts and visibility changes")

    output_path: bpy.props.StringProperty(
        name="Output Path",
        description="Directory to save minimap shots",
        subtype='DIR_PATH',
        default=""
    )

    jpexs_path: bpy.props.StringProperty(
        name="JPEXS Folder",
        description="Folder containing ffdec-cli.exe",
        subtype='DIR_PATH',
        default=""
    )

    shot_resolution: bpy.props.IntProperty(
        name="Manual Quality",
        description="Resolution for the minimap shot (pixels)",
        default=2048,
        min=1024,
    )

    shot_quality: bpy.props.EnumProperty(
        name="Map Quality",
        description="Quick selector for shot resolution",
        items=(
            ('LOW', "Low", "", 0),
            ('MEDIUM', "Medium", "", 1),
            ('HIGH', "High", "", 2),
            ('ULTRA', "Ultra", "", 3),
        ),
        default='MEDIUM',
        update=update_shot_quality,
    )

    author: bpy.props.StringProperty(
        name="Author",
        description="Author name written into exported XML",
        default=""
    )

    entity_color: bpy.props.FloatVectorProperty(
        name="Entity Color",
        description="Color for entities",
        subtype='COLOR',
        size=4,
        min=0.0,
        max=1.0,
        default=ENTITY_COLOR, update=palette_updated
    )

    shell_color: bpy.props.FloatVectorProperty(
        name="Shell Color",
        description="Color for shell objects",
        subtype='COLOR',
        size=4,
        min=0.0,
        max=1.0,
        default=SHELL_COLOR, update=palette_updated
    )

    background_color: bpy.props.FloatVectorProperty(
        name="Background Color",
        description="Color for viewport background",
        subtype='COLOR',
        size=4,
        min=0.0,
        max=1.0,
        default=WALLS_COLOR, update=palette_updated
    )

    show_background: bpy.props.BoolProperty(
        name="Background",
        description="Include the background layer in the final merged SVG",
        default=True
    )

    auto_walls_from_shell: bpy.props.BoolProperty(
        name="Automatically create walls from shell",
        description="Add an offset of the shell contour to the walls layer",
        default=False
    )

    square_corners: bpy.props.BoolProperty(
        name="Straighten Shell Corners", default=True,
        description="Square small bevels between nearly perpendicular edges and align slight axis deviations")
    world_wall_width: bpy.props.BoolProperty(
        name="Resolution Independent Walls", default=True,
        description="Measure thickness in world units using camera scale. Disable for legacy pixel width")
    wall_thickness: bpy.props.FloatProperty(
        name="Wall Thickness",
        description="Outward Shell offset in world units, or the legacy value when resolution independence is off",
        precision=4,
        default=0.001,
        min=0.0
    )

    custom_paint_color: bpy.props.FloatVectorProperty(
        name="Custom Paint Color",
        description="Color applied to selected meshes",
        subtype='COLOR',
        size=4,
        min=0.0,
        max=1.0,
        default=(1.0, 1.0, 1.0, 1.0)
    )


    def draw(self, context):
        layout = self.layout
        layout.row(align=True).prop(self, 'tab', expand=True)
        layout.separator()
        if self.tab == 'THANKS':
            message = layout.row()
            message.alignment = 'CENTER'
            message.label(text='Thank you for using the add-on!', translate=False)
            emoji = layout.row()
            emoji.alignment = 'CENTER'
            emoji.scale_y = 1.5
            emoji.label(text='🪄✨', translate=False)
            links = layout.row(align=True)
            links.alignment = 'CENTER'
            links.operator('wm.url_open', text='GitHub', icon='URL').url = GITHUB_URL
            links.operator('wm.url_open', text='Potrace', icon='URL').url = 'https://potrace.sourceforge.net/'
            links.operator('wm.url_open', text='JPEXS', icon='URL').url = 'https://github.com/jindrapetrik/jpexs-decompiler'
            links.operator('wm.url_open', text='Sollumz', icon='URL').url = 'https://github.com/Sollumz/Sollumz'
            return
        if self.tab == 'COLORS':
            draw_palette(layout, self)
            draw_custom_paint(layout.box(), self)
            layout.prop(self, 'color_tolerance')
            layout.prop(self, 'sync_palette')
            return
        if self.tab == 'ADVANCED':
            self.draw_advanced(layout)
            return
        if self.tab == 'POTRACE':
            layout.prop(self, 'parallel_vectorization')
            for field in POTRACE_FIELDS:
                row = layout.row()
                row.enabled = field != 'potrace_opttolerance' or self.potrace_opticurve
                row.prop(self, field)
            layout.operator('gtaminimap.reset_potrace', icon='FILE_REFRESH')
            return
        layout.prop(self, "output_path")
        layout.prop(self, "jpexs_path")
        row = layout.row()
        row.enabled = not self.manual_quality
        row.prop(self, "shot_quality")
        layout.prop(self, "manual_quality")
        row = layout.row()
        row.enabled = self.manual_quality
        row.prop(self, "shot_resolution")
        layout.prop(self, "author")
        layout.operator('wm.url_open', text='GitHub', icon='URL').url = GITHUB_URL
        layout.separator()
        layout.prop(self, 'background_enabled')
        box = layout.box()
        box.enabled = self.background_enabled
        box.prop(self, 'background_expanded', icon='TRIA_DOWN' if self.background_expanded else 'TRIA_RIGHT', emboss=False)
        if self.background_expanded:
            box.prop(self, 'background_mode', expand=True)
            row = box.row()
            row.enabled = self.background_mode == 'SHELL'
            row.prop(self, 'wall_thickness')

    def draw_advanced(self, layout):
        layout.prop(self, 'hide_export_settings')
        box = layout.box()
        box.prop(self, 'square_corners')
        box.prop(self, 'world_wall_width')
        box.prop(self, 'ortho_scale_margin')
        box.prop(self, 'camera_clipping_margin')
        box.prop(self, 'camera_height_offset')
        layout.prop(self, 'auto_hide_collisions')
        layout.prop(self, 'hide_doors')
        layout.prop(self, 'show_workload_warning')
        layout.prop(self, 'keep_source_svg')
        layout.prop(self, 'debug_info')
        if self.debug_info:
            debug_options = layout.box().column(align=True)
            debug_options.prop(self, 'debug_scene')
            debug_options.prop(self, 'debug_camera')
            debug_options.prop(self, 'debug_floor_detection')
            debug_options.prop(self, 'debug_render')
            debug_options.prop(self, 'debug_svg')
            debug_options.prop(self, 'debug_gfx')
            debug_options.prop(self, 'debug_performance')




classes = (GTAMINIMAP_Preferences, GTAMINIMAP_OT_reset_potrace)
