"""Output directories and reversible publication of a single MLO."""

import os
from pathlib import Path
import re
import shutil

import bpy


def export_directory(prefs):
    configured_path = getattr(prefs, 'output_path', '')
    blend_path = Path(bpy.data.filepath) if bpy.data.filepath else None
    if configured_path.strip():
        directory = Path(bpy.path.abspath(configured_path))
        if not directory.is_dir():
            raise NotADirectoryError(f'Output Path is not an existing folder ({directory}). Check the add-on preferences.')
    else:
        directory = blend_path.parent if blend_path else Path.cwd()
    blend_name = blend_path.stem if blend_path else 'Untitled'
    return directory.resolve() / f'Minimap_{blend_name}'


def source_directory(target_dir, name):
    # An unnamed legacy SVG-only export has no associated camera group.
    if name and (name.endswith(('.', ' ')) or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
                 or (os.name == 'nt' and os.path.isreserved(name))):
        raise ValueError("MLO Name must be a valid folder name for SVG export.")
    return target_dir / 'Sources' / name


def publish_export(target_dir, source_dir, outputs, removals):
    # Only one MLO is published per transaction, so backup filenames are unique.
    destinations = [(path, (source_dir if path.suffix == '.svg' else target_dir) / path.name)
                    for path in outputs]
    backup = target_dir / ".minimap_publish"
    try:
        backup.mkdir()
    except FileExistsError as exc:
        raise RuntimeError(f"Another export is publishing or recovery is needed in {backup}") from exc
    originals = []
    installed = []
    created = []
    try:
        keep_sources = any(path.suffix == '.svg' for path in outputs)
        for folder in dict.fromkeys((target_dir / 'Sources', source_dir)):
            if folder.is_symlink() or folder.is_junction() or (folder.exists() and not folder.is_dir()):
                raise OSError(f"Expected a regular folder: {folder}")
            if keep_sources and not folder.exists():
                folder.mkdir()
                created.append(folder)
        for dest in [dest for _, dest in destinations] + [source_dir / name for name in removals]:
            if dest.is_symlink() or (dest.exists() and not dest.is_file()):
                raise OSError(f"Expected a regular file: {dest}")
            if dest.exists():
                dest.replace(backup / dest.name)
                originals.append(dest)
        for path, dest in destinations:
            path.replace(dest)
            installed.append(dest)
    except Exception:
        try:
            for dest in reversed(installed):
                if dest not in originals:
                    dest.unlink()
            for dest in reversed(originals):
                (backup / dest.name).replace(dest)
            for folder in reversed(created):
                folder.rmdir()
        except OSError as exc:
            raise RuntimeError(f"Rollback incomplete. Recover previous files from {backup}: {exc}") from exc
        backup.rmdir()
        raise
    shutil.rmtree(backup)
