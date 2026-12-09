"""Optional final Refresh visibility actions for Sollumz 2.9 scenes."""

import bpy


DOOR_ATTRIBUTES = {'IS_NORMAL_DOOR', 'IS_GARAGE_DOOR', 'IS_SLIDING_DOOR'}


def hide_mlo_doors(context, debug):
    name = context.scene.mlo_name.strip()
    archetypes = [archetype for ytyp in getattr(context.scene, 'ytyps', ()) for archetype in ytyp.archetypes]
    matches = [a for a in archetypes if a.type == 'sollumz_archetype_mlo' and a.name == name]
    if len(matches) != 1:
        return ['Doors were not hidden: a unique MLO archetype matching MLO Name is required.']
    archetype = matches[0]
    door_archetypes = {a.name.casefold() for a in archetypes if a.name and a.special_attribute in DOOR_ATTRIBUTES}
    portal_ids = {str(portal.id) for portal in archetype.portals if portal.id >= 0}
    hidden = set()
    warnings = []
    for entity in archetype.entities:
        # Sollumz stores the enum number as the portal ID (not an index).
        # Reading the RNA enum invokes an owner/cache lookup that can update YTYP.
        # Read its saved IDProperty directly, without invoking that callback.
        portal_id = str(entity.get('attached_portal_id', -1))
        if entity.archetype_name.casefold() in door_archetypes:
            reason = 'door archetype'
        elif portal_id in portal_ids and not entity.flags.flag6:  # Sollumz's Static entity flag
            reason = f'non-static entity attached to portal {portal_id}'
        else:
            continue
        root = entity.linked_object
        if root is None:
            debug(f'[Minimap doors] {entity.archetype_name} ({reason}): no linked object')
            continue
        debug(f'[Minimap doors] {root.name}: {reason}')
        for obj in (root, *root.children_recursive):
            if obj.name in hidden or obj.name not in context.view_layer.objects:
                continue
            try:
                # Layer rendering changes hide_viewport; local hide_set survives
                # those temporary layer switches and also hides ordinary previews.
                obj.hide_set(True, view_layer=context.view_layer)
                hidden.add(obj.name)
            except RuntimeError as exc:
                warnings.append(f"Could not hide door object '{obj.name}': {exc}")
    debug(f'[Minimap doors] Hidden objects: {sorted(hidden)}')
    return warnings


def hide_collisions(debug):
    try:
        operator = bpy.ops.sollumz.hide_collisions
        if not operator.poll():
            return 'Sollumz Hide Collisions is unavailable in the current context.'
        result = operator()
        if result != {'FINISHED'}:
            return 'Sollumz Hide Collisions did not finish successfully.'
        debug('[Minimap] Sollumz Hide Collisions completed')
    except Exception as exc:
        return f'Sollumz Hide Collisions could not run: {exc}'
    return None
