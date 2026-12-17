"""Restore the Blender settings changed during minimap preview and export."""

from contextlib import contextmanager

from bpy.app.handlers import load_pre, persistent, save_pre, save_post, save_post_fail

from . import export_session


_previews = {}
_suspended = []
_shading_fields = ('light', 'color_type', 'background_type', 'background_color',
                   'show_backface_culling', 'show_cavity')


def _read_shading(space):
    shading = space.shading
    return {field: tuple(shading.background_color) if field == 'background_color'
            else getattr(shading, field) for field in _shading_fields}


class PreviewState:
    def __init__(self, scene):
        self.scene = scene
        self.camera = scene.camera
        self.resolution = scene.render.resolution_x, scene.render.resolution_y
        self.show_collisions = getattr(scene, 'sollumz_show_collisions', None)
        self.shading = {}
        self.colors = {}
        self.auto_roles = {}
        self.visibility = {}

    def apply_shading(self, screen, background_color):
        if screen is None:
            return
        for area in screen.areas:
            if area.type != 'VIEW_3D':
                continue
            for space in area.spaces:
                if space.type != 'VIEW_3D':
                    continue
                shading = space.shading
                if space not in self.shading:
                    self.shading[space] = _read_shading(space)
                shading.light = 'FLAT'
                shading.color_type = 'OBJECT'
                shading.background_type = 'VIEWPORT'
                shading.background_color = background_color
                shading.show_backface_culling = True
                shading.show_cavity = False

    def set_color(self, obj, color):
        previous = tuple(obj.color)
        obj.color = color
        self.colors.setdefault(obj, previous)

    @contextmanager
    def track_visibility(self, view_layer):
        before = {obj: obj.hide_get(view_layer=view_layer) for obj in view_layer.objects}
        try:
            yield
        finally:
            for obj, hidden in before.items():
                if obj.hide_get(view_layer=view_layer) != hidden:
                    self.visibility.setdefault((view_layer, obj), hidden)

    def snapshot(self):
        """Capture the current values of only the fields touched by this preview."""
        current = PreviewState(self.scene)
        for space in self.shading:
            try:
                current.shading[space] = _read_shading(space)
            except ReferenceError:
                continue
        for obj in self.colors:
            try:
                current.colors[obj] = tuple(obj.color)
            except ReferenceError:
                continue
        for layer, obj in self.visibility:
            try:
                if obj.name in layer.objects:
                    current.visibility[layer, obj] = obj.hide_get(view_layer=layer)
            except ReferenceError:
                continue
        return current

    def restore(self):
        try:
            # Removed cameras must not prevent restoring the rest of the scene.
            try:
                self.scene.camera = self.camera
            except ReferenceError:
                self.scene.camera = None
            self.scene.render.resolution_x, self.scene.render.resolution_y = self.resolution
            if self.show_collisions is not None:
                self.scene.sollumz_show_collisions = self.show_collisions
        except ReferenceError:
            pass

        for space, settings in self.shading.items():
            try:
                for field, value in settings.items():
                    setattr(space.shading, field, value)
            except ReferenceError:
                continue
        for obj, color in self.colors.items():
            try:
                obj.color = color
            except ReferenceError:
                continue
        for (view_layer, obj), hidden in self.visibility.items():
            try:
                if obj.name in view_layer.objects:
                    obj.hide_set(hidden, view_layer=view_layer)
            except ReferenceError:
                continue


def active_preview(scene):
    return _previews.get(scene.session_uid)


def begin_preview(scene):
    state = active_preview(scene)
    if state is None:
        # Viewports and some object datablocks are shared when switching scenes.
        _restore_previews()
        state = _previews[scene.session_uid] = PreviewState(scene)
    return state


def end_preview(scene):
    state = active_preview(scene)
    if state is None:
        return False
    state.restore()
    del _previews[scene.session_uid]
    return True


def _restore_previews():
    for state in _previews.values():
        state.restore()
    _previews.clear()


@persistent
def _on_load(_dummy):
    _previews.clear()
    _suspended.clear()


@persistent
def _before_save(_dummy):
    # A modal export can temporarily hide whole layers. Unwind it before
    # serializing the scene, including when another window initiates a save.
    export_session.stop_export()
    if _suspended:
        return
    for original in _previews.values():
        try:
            _suspended.append(original.snapshot())
            original.restore()
        except ReferenceError:
            continue


@persistent
def _after_save(_dummy):
    while _suspended:
        _suspended.pop().restore()


_handlers = ((load_pre, _on_load), (save_pre, _before_save),
             (save_post, _after_save), (save_post_fail, _after_save))


def register():
    for handlers, callback in _handlers:
        if callback not in handlers:
            handlers.append(callback)


def unregister():
    for handlers, callback in _handlers:
        if callback in handlers:
            handlers.remove(callback)
    _suspended.clear()
    _restore_previews()


@contextmanager
def temporary_render_settings(scene, resolution, space=None):
    local = getattr(space, 'use_local_camera', False)
    local_camera = space.camera if local else None
    render = scene.render
    image = render.image_settings
    camera = scene.camera
    filepath, film_transparent = render.filepath, render.film_transparent
    resolution_before = render.resolution_x, render.resolution_y
    file_format, color_mode, color_depth = image.file_format, image.color_mode, image.color_depth
    try:
        image.file_format = 'PNG'
        render.resolution_x = render.resolution_y = resolution
        yield
    finally:
        try:
            scene.camera = camera
        except ReferenceError:
            scene.camera = None
        if local:
            try:
                space.camera = local_camera
            except ReferenceError:
                pass
        render.filepath, render.film_transparent = filepath, film_transparent
        render.resolution_x, render.resolution_y = resolution_before
        image.file_format, image.color_mode, image.color_depth = file_format, color_mode, color_depth
