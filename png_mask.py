"""Encode Blender's rendered PNGs as top-down, byte-padded PBM rows."""

from contextlib import closing, nullcontext, ExitStack

import bpy
import numpy as np

try:
    import OpenImageIO as oiio
except ImportError:
    oiio = None


def _blender_rows(path, measure):
    # 16-bit PNGs use Blender's color management and premultiplied alpha.
    with measure('PNG decoding'):
        image = bpy.data.images.load(str(path))
        try:
            width, height = image.size
            channels, depth = image.channels, image.depth
            if not width or not height or channels < 3:
                raise ValueError(f'Invalid render image: {path.name}')
            pixels = np.empty((height, width, channels), dtype=np.float32)
            image.pixels.foreach_get(pixels.reshape(-1))
        finally:
            bpy.data.images.remove(image)
    for top in range(height, 0, -128):
        yield pixels[max(0, top - 128):top][::-1], height, depth not in (24, 48, 96)


def _rows(path, measure):
    with path.open('rb') as stream:
        header = stream.read(29)
        if len(header) != 29 or not header.startswith(b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR'):
            raise ValueError(f'Invalid render image: {path.name}')
        stream.seek(-12, 2)
        if stream.read() != b'\0\0\0\0IEND\xaeB\x60\x82':
            raise ValueError(f'Incomplete PNG: {path.name}')
    if oiio is None or header[24] != 8 or header[25] not in (2, 6) or header[28]:
        yield from _blender_rows(path, measure)
        return

    with measure('PNG decoding'):
        config = oiio.ImageSpec()
        config.attribute('oiio:UnassociatedAlpha', 1)
        image = oiio.ImageInput.open(str(path), config)
        if image is None:
            raise ValueError(f'Cannot decode {path.name}: {oiio.geterror()}')
    try:
        spec = image.spec()
        width, height, channels = spec.width, spec.height, spec.nchannels
        if channels not in (3, 4) or not width or not height:
            raise ValueError(f'Invalid render image: {path.name}')
        for start in range(0, height, 128):
            stop = min(height, start + 128)
            with measure('PNG decoding'):
                band = image.read_scanlines(0, 0, start, stop, 0, 0, channels, oiio.UINT8)
                if band is None or band.shape != (stop - start, width, channels):
                    raise ValueError(f'Cannot read {path.name}: {image.geterror()}')
            yield band, height, channels == 4
    finally:
        image.close()


def save_paint_masks(path, paths, performance):
    """Split one depth-tested object-ID image into PBMs, keeping only one band in memory."""
    measure = performance.measure
    found = set()
    size = None
    with ExitStack() as stack:
        files = {key: stack.enter_context(p.open('wb')) for key, p in paths.items()}
        rows = stack.enter_context(closing(_rows(path, measure)))
        for band, height, _ in rows:
            with measure('PBM generation'):
                if size is None:
                    size = band.shape[1], height
                    for stream in files.values():
                        stream.write(('P4\n%d %d\n' % size).encode('ascii'))
                bits = band > (127 if band.dtype == np.uint8 else 0.5)
                ids = bits[..., 0].astype(np.uint8) + 2 * bits[..., 1].astype(np.uint8) + 4 * bits[..., 2].astype(np.uint8)
                if bits.shape[2] == 4:
                    ids[~bits[..., 3]] = 0
                for code, (key, stream) in enumerate(files.items(), 1):
                    mask = ids == code
                    if mask.any():
                        found.add(key)
                    stream.write(np.packbits(mask, axis=1, bitorder='big').tobytes())
    return found, size


def save_potrace_ready(png_path, out_path, bg_color, *, transparency_background=None, performance=None):
    measure = performance.measure if performance is not None and performance.enabled else nullcontext
    color = bg_color if transparency_background is None else transparency_background
    # Match Blender's normalized byte channels without expanding an entire frame.
    values = np.arange(256, dtype=np.float32) * np.float32(1 / 255)
    different = np.abs(values[:, None].astype(np.float64) - np.asarray(color[:3])) > 1e-6
    found = False
    size = None
    with closing(_rows(png_path, measure)) as rows, out_path.open('wb') as stream:
        for band, height, compare in rows:
            with measure('PBM generation'):
                if size is None:
                    width = band.shape[1]
                    size = width, height
                    stream.write(f'P4\n{width} {height}\n'.encode('ascii'))
                byte = band.dtype == np.uint8
                if band.shape[2] >= 4:
                    mask = band[..., 3] > (127 if byte else 0.5)
                else:
                    mask = np.ones(band.shape[:2], dtype=bool)
                if compare and mask.any():
                    foreground = np.zeros_like(mask)
                    for i in range(3):
                        channel = band[..., i]
                        if byte:
                            foreground |= different[channel, i]
                        else:
                            foreground |= np.abs(channel.astype(np.float64) - color[i]) > 1e-6
                    mask &= foreground
                found = found or bool(mask.any())
                stream.write(np.packbits(mask, axis=1, bitorder='big').tobytes())
    return found, size
