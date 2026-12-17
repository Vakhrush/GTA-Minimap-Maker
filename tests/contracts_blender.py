"""Export contracts for camera validation, geometry and publication."""
import importlib.util
from itertools import combinations
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
from unittest.mock import patch
import xml.etree.ElementTree as ET

import bpy

sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('contract_test', root / '__init__.py')
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
entry = bpy.context.preferences.addons.new()
entry.module = spec.name
addon.register()
op = addon.operator
prefs = entry.preferences
scene = bpy.context.scene
scene.mlo_name = 'building'
space = next(a.spaces.active for a in bpy.context.screen.areas if a.type == 'VIEW_3D')


def floors():
    mlo = NS(type='sollumz_archetype_mlo', name='building', rooms=[])
    data = NS(mlo_name='building', ytyps=[NS(archetypes=[mlo])])
    for size in range(1, 6):
        for ids in combinations(range(-1, 4), size):
            mlo.rooms = [NS(floor_id=i, name=str(i)) for i in reversed(ids + ids)]
            assert addon.floor_cameras.detect_floor_ids(data) == (list(ids), None)
            addon.floor_cameras.validate_export_floors(data, list(ids))
            addon.floor_cameras.prepare_floor_cameras(scene, ids)
            actual = addon.floor_cameras.active_floor_cameras(scene)
            assert [(i, svg, shape) for i, _, svg, shape in actual] == [
                (i, 3 + i * 2, 3 + i * 2) for i in ids]
            assert len({cam for _, cam, _, _ in actual}) == size
    for ids in ([], [-2], [0, 4]):
        mlo.rooms = [NS(floor_id=i, name=str(i)) for i in ids]
        result, warning = addon.floor_cameras.detect_floor_ids(data)
        assert result == [0] and warning
    data.ytyps[0].archetypes.append(mlo)
    assert 'Multiple' in addon.floor_cameras.detect_floor_ids(data)[1]
    print('FLOOR_IDS_PASSED')


def rollback(work):
    target = work / 'target'
    sources = addon.export_files.source_directory(target, 'building')
    sources.mkdir(parents=True)
    (target / 'map.gfx').write_bytes(b'old gfx')
    original = {'3.svg': b'old', '5.svg': b'remove', 'user.txt': b'keep'}
    for name, content in original.items():
        (sources / name).write_bytes(content)
    outputs = [work / name for name in ('3.svg', '7.svg', 'map.gfx')]
    for path in outputs:
        path.write_bytes(b'new')
    replace = Path.replace

    def fail_last(path, dest):
        if path == outputs[-1]:
            assert (sources / '7.svg').read_bytes() == b'new'
            raise PermissionError('file locked')
        return replace(path, dest)

    with patch.object(Path, 'replace', fail_last):
        try:
            addon.export_files.publish_export(target, sources, outputs, ['5.svg'])
        except PermissionError as error:
            assert str(error) == 'file locked'
        else:
            raise AssertionError('publication unexpectedly succeeded')
    assert {p.name: p.read_bytes() for p in sources.iterdir()} == original
    assert (target / 'map.gfx').read_bytes() == b'old gfx'
    assert not (target / '.minimap_publish').exists()
    print('ROLLBACK_PASSED')


def gfx_validation(work, camera):
    prefs.jpexs_path = str(work)
    (work / 'ffdec-cli.exe').touch()
    for i in (1, 3):
        (work / f'{i}.svg').write_text('<svg/>')
    target = work / f'int{addon.gfx_builder.joaat(scene.mlo_name)}.gfx'
    target.write_bytes(b'previous')
    report = (b'Importing character 1 from file 1.svg\n'
              b'Importing character 3 from file 3.svg\n2 shapes successfully imported\n')

    def fake_ffdec(exe, stage, source, dest, *args):
        yield from ()
        if stage == '-swf2xml':
            if payload != b'missing XML':
                dest.write_text('<broken' if payload == b'bad XML' else '<xml/>')
        elif stage == '-xml2swf':
            if payload != b'missing SWF':
                dest.write_bytes(b'swf')
        else:
            assert stage == '-importShapes'
            dest.write_bytes(payload)
            return NS(stdout=stdout)

    with patch.object(addon.gfx_builder, 'ffdec_steps', fake_ffdec):
        for payload, stdout, message in [
            (b'missing XML', report, 'did not produce XML'),
            (b'bad XML', report, 'produced invalid XML'),
            (b'missing SWF', report, 'did not produce a movie'),
            (b'GFX', report, 'invalid or incomplete'),
            (b'GFX0\x08\0\0\0', report, 'invalid or incomplete'),
            (b'BAD0\x08\0\0\0', report, 'invalid or incomplete'),
            (b'GFX0\x09\0\0\0', report, 'invalid or incomplete'),
            (b'', report.replace(b'2 shapes', b'1 shapes'), 'imported 1 of 2'),
            (b'', report.replace(b'3.svg', b'5.svg'), 'did not confirm'),
        ]:
            try:
                addon.gfx_builder.build_gfx(work, scene.mlo_name, [(3, 10, camera)])
            except RuntimeError as exc:
                assert message in str(exc), exc
            else:
                raise AssertionError('bad GFX accepted')
            assert target.read_bytes() == b'previous'
    print('GFX_VALIDATION_PASSED')


def offsets(camera):
    def empty(name):
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        return obj

    mlo = empty(scene.mlo_name)
    parent = empty('offset')
    parent.location = (5, -7, 0)
    camera.location = (4, 6, 10)
    mlo.location = (1, 2, 0)
    xml = ('<item type="PlaceObject2Tag" characterId="3">'
           '<matrix translateX="0" translateY="0" scaleX="1" scaleY="1"/></item>')

    def translation():
        bpy.context.view_layer.update()
        result = addon.gfx_builder.update_gfx_xml(xml, mlo.name, 42, [(3, 10, camera)], '')
        matrix = ET.fromstring(result).find('matrix')
        return int(matrix.get('translateX')), int(matrix.get('translateY'))

    assert translation() == (-400, -1800)
    camera.parent = parent
    assert translation() == (600, -400)
    camera.parent = None
    camera.delta_location = (5, -7, 0)
    assert translation() == (600, -400)
    camera.delta_location = (0, 0, 0)
    mlo.parent = parent
    assert translation() == (-1400, -3200)
    camera.parent = parent
    assert translation() == (-400, -1800)  # Shared translation cancels out.
    mlo.delta_location = (0.25, -0.5, 0)
    assert translation() == (-450, -1900)
    mlo.delta_location = (0, 0, 0)
    camera.parent = None
    mlo.parent = None
    print('GFX_OFFSETS_PASSED')


def preflight(camera, work):
    prefs.output_path = str(work)
    scene.mlo_name = ''
    space.region_3d.view_perspective = 'CAMERA'
    operator = op.GTAMINIMAP_OT_make_shot
    messages = []
    instance = NS(report=lambda level, message: messages.append(message))

    def reject(reason):
        messages.clear()
        assert operator.execute(instance, bpy.context) == {'CANCELLED'}
        assert reason in messages[-1] and not output.called, messages
        if reason != 'Solid':
            assert 'FloorID 0' in messages[-1] and camera.name in messages[-1]

    with patch.object(addon.export_pipeline, 'export_directory', side_effect=ValueError('reached output')) as output:
        camera.rotation_euler.x = 0.3
        reject('rotation')
        camera.rotation_euler.x = 0
        camera.data.type = 'PERSP'
        reject('Orthographic')
        assert camera.data.type == 'PERSP'
        camera.data.type = 'ORTHO'
        parent = scene.objects['offset']
        parent.rotation_euler.z = 0.25
        camera.parent = parent
        reject('world camera rotation')
        camera.parent = None
        camera.delta_rotation_euler.y = 0.1
        reject('rotation')
        camera.delta_rotation_euler.y = 0
        constraint = camera.constraints.new('COPY_ROTATION')
        constraint.target = parent
        reject('world camera rotation')
        camera.constraints.remove(constraint)
        clip_end = camera.data.clip_end
        camera.data.clip_end = camera.data.clip_start
        reject('clipping')
        camera.data.clip_end = clip_end
        space.shading.type = 'WIREFRAME'
        reject('Solid')
        assert space.shading.type == 'WIREFRAME'
        space.shading.type = 'SOLID'
        assert operator.execute(instance, bpy.context) == {'CANCELLED'}
        assert output.called and messages[-1] == 'reached output', messages
    scene.mlo_name = 'building'
    print('CAMERA_PREFLIGHT_PASSED')


def visibility(work):
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    viewport = area, region, space
    obj = scene.objects['Cube']
    obj.hide_viewport = True
    path = work / 'hidden.png'
    observed = []

    def render(**kwargs):
        observed.append(obj.hide_viewport)
        path.write_bytes(b'probe')
        return {'FINISHED'}

    proxy = NS(ops=NS(render=NS(opengl=render)))
    bpy.context.view_layer.update()
    with (patch.object(addon.export_pipeline, 'bpy', proxy), addon.scene_state.temporary_render_settings(scene, 1024),
          addon.export_layers.ExportLayers(bpy.context, space, addon.preferences.export_colors(prefs), addon.export_layers.ExportPerformance(False)) as layers):
        assert all(obj not in objects for objects in layers.members.values())
        layers.switch('shell')
        addon.export_pipeline.render_layer(bpy.context, viewport, path)
    assert obj.hide_viewport and len(observed) == 1
    assert observed == [True], 'render_layer revealed a disabled mesh'
    print('HIDDEN_MESH_PASSED')
    prefs.background_enabled, prefs.background_mode = True, 'FILL'
    empty_scene = bpy.data.scenes.new('no geometry')
    for enabled, mode in ((True, 'FILL'), (True, 'SHELL'), (False, 'FILL')):
        prefs.background_enabled, prefs.background_mode = enabled, mode
        try:
            context = NS(scene=empty_scene)
            with addon.export_layers.ExportLayers(context, space, addon.preferences.export_colors(prefs), addon.export_layers.ExportPerformance(False)) as layers:
                addon.external_tools.complete(addon.export_pipeline.export_floors(
                    context, prefs, work, viewport, [(2, None, 7, 7)], False, layers, 0.98))
        except RuntimeError as exc:
            assert 'No visible geometry' in str(exc)
        else:
            raise AssertionError('empty floor accepted')
        assert not (work / '7.svg').exists()
    print('EMPTY_FLOOR_PASSED')


def source_isolation(work):
    prefs.output_path = str(work)
    prefs.keep_source_svg = True
    operator = op.GTAMINIMAP_OT_make_shot
    target = addon.export_files.export_directory(prefs)
    target.mkdir()
    (target / '3.svg').write_text('legacy')
    assert addon.export_files.source_directory(target, '') == target / 'Sources'
    for invalid in ('..', '../outside', 'a/b', r'a\b', 'C:drive', 'a.'):
        try:
            addon.export_files.source_directory(target, invalid)
        except ValueError:
            continue
        raise AssertionError(invalid)

    def fake_floors(context, prefs, folder, viewport, cameras, *args):
        yield from ()
        for _, _, index, _ in cameras:
            (folder / f'{index}.svg').write_text(scene.mlo_name)

    def fake_gfx(folder, name, floors, *, output_dir, performance):
        yield from ()
        (output_dir / f'int{addon.gfx_builder.joaat(name)}.gfx').write_text(name)

    instance = NS(report=lambda level, message: print(message))
    with patch.object(addon.export_pipeline, 'export_floors', fake_floors), patch.object(addon.gfx_builder, 'gfx_steps', fake_gfx):
        for name in ('first', 'second'):
            scene.mlo_name = name
            addon.floor_cameras.prepare_floor_cameras(scene, [-1, 0, 2] if name == 'first' else [0])
            assert operator.execute(instance, bpy.context) == {'FINISHED'}
        first = target / 'Sources' / 'first'
        second = target / 'Sources' / 'second'
        assert {p.name for p in first.iterdir()} == {'1.svg', '3.svg', '7.svg'}
        assert {p.name for p in second.iterdir()} == {'3.svg'}
        assert (second / '3.svg').read_text() == 'second'
        prefs.keep_source_svg = False
        assert operator.execute(instance, bpy.context) == {'FINISHED'}
        assert not (second / '3.svg').exists()
        assert (target / '3.svg').read_text() == 'legacy'
        for filename in ('1.svg', '3.svg', '7.svg'):
            assert (first / filename).read_text() == 'first'
    assert sorted(p.read_text() for p in work.rglob('int*.gfx')) == ['first', 'second']
    print('SOURCE_ISOLATION_PASSED')


try:
    floors()
    camera = addon.floor_cameras.prepare_floor_cameras(scene, [0])[0].camera
    with tempfile.TemporaryDirectory(dir=root / 'tests') as folder:
        work = Path(folder)
        rollback(work)
        gfx_validation(work, camera)
        offsets(camera)
        preflight(camera, work)
        visibility(work)
        isolated = work / 'multiple'
        isolated.mkdir()
        source_isolation(isolated)
finally:
    addon.unregister()
    bpy.context.preferences.addons.remove(entry)
print('CONTRACTS_PASSED')
