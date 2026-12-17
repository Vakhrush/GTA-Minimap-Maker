"""Drive the export generator on Blender's main thread, once per UI timer tick."""
from dataclasses import dataclass
from time import monotonic

import bpy
from bpy.app.handlers import persistent


active = None


@dataclass(frozen=True)
class Phase:
    title: str
    start: float
    end: float
    steps: int


class ExportJob:
    def __init__(self, context, steps):
        self.steps = steps
        self.window = context.window
        self.manager = context.window_manager
        self.area = context.area
        self.scene = context.scene
        self.view_layer = context.view_layer
        self.timer = None
        self.fraction = 0.0
        self.title = 'Exporting minimap'
        self.stage = 'Preparing'
        self.cancelled = False
        self.next_tick = 0.0

    def advance(self):
        try:
            event = next(self.steps)
        except StopIteration as done:
            return done.value
        if isinstance(event, Phase):
            self.phase = event
            self.title = event.title
            self.fraction = event.start
            self.index = 0
            self.stage = 'Preparing'
        elif event is not None:
            self.stage = event
            phase = self.phase
            self.fraction = phase.start + (phase.end - phase.start) * self.index / phase.steps
            self.index += 1
        if event is not None:
            self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def close(self):
        global active
        try:
            # GeneratorExit unwinds the process job, visibility, render and file contexts.
            self.steps.close()
        finally:
            if active is self:
                active = None
            if self.timer is not None:
                self.manager.event_timer_remove(self.timer)
                self.timer = None
            for window in self.manager.windows:
                for area in window.screen.areas:
                    if area.type == 'VIEW_3D':
                        area.tag_redraw()


def begin(operator, context, steps):
    global active
    if active is not None:
        operator.report({'WARNING'}, 'An export is already running.')
        return {'CANCELLED'}
    job = ExportJob(context, steps)
    try:
        result = job.advance()
        if result != {'RUNNING_MODAL'}:
            job.close()
            return result
        active = job
        operator._job = job
        job.timer = job.manager.event_timer_add(0.04, window=job.window)
        job.manager.modal_handler_add(operator)
        return result
    except Exception:
        job.close()
        raise


def modal(operator, context, event):
    job = operator._job
    if job is not active:
        return {'CANCELLED'}
    if (event.type == 'ESC' or job.cancelled or context.scene != job.scene
            or context.view_layer != job.view_layer or job.area not in list(context.screen.areas)
            or job.area.type != 'VIEW_3D'):
        job.close()
        operator.report({'INFO'}, 'Minimap export cancelled. Previous files preserved.')
        return {'CANCELLED'}
    if event.type == 'TIMER':
        now = monotonic()
        if now < job.next_tick:
            return {'PASS_THROUGH'}
        job.next_tick = now + 0.025
        try:
            result = job.advance()
        except Exception:
            job.close()
            raise
        if result != {'RUNNING_MODAL'}:
            job.close()
            if result == {'FINISHED'}:
                message = 'Preview opened.' if operator.target == 'PREVIEW' else 'Minimap export complete.'
                operator.report({'INFO'}, message)
            return result
        return {'PASS_THROUGH'}
    # Keep the sidebar button usable while preventing edits in the viewport.
    if event.type in {'MOUSEMOVE', 'LEFTMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
        for region in job.area.regions:
            if (region.type == 'UI' and region.x <= event.mouse_x < region.x + region.width
                    and region.y <= event.mouse_y < region.y + region.height):
                return {'PASS_THROUGH'}
    return {'RUNNING_MODAL'}


class GTAMINIMAP_OT_cancel_export(bpy.types.Operator):
    """Stop the active export and keep previous files"""
    bl_idname = 'gtaminimap.cancel_export'
    bl_label = 'Cancel Export'

    def execute(self, context):
        if active is None:
            return {'CANCELLED'}
        active.cancelled = True
        return {'FINISHED'}


@persistent
def stop_export(_dummy=None):
    if active is not None:
        active.close()


classes = (GTAMINIMAP_OT_cancel_export,)
