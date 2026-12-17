# GTA Minimap Maker

Blender addon for generating GTA V MLO minimaps directly from Blender scenes with Sollumz.

The addon automatically renders an orthographic top view, converts it into vector graphics using Potrace, imports the vector into a GFX template using JPEXS Free Flash Decompiler and exports a ready-to-use minimap for GTA V.

---

## Video Tutorial

[Watch the GTA Minimap Maker tutorial on YouTube](https://www.youtube.com/watch?v=cxDXExwygJg)

---

## Features

- One-click minimap generation
- Automatic orthographic rendering
- Layered rendering (Background, Shell, Entity, Walls, Custom)
- Automatic SVG generation using Potrace
- Automatic GFX generation using JPEXS
- Automatic JOAAT hash generation
- Multicolor Custom Paint with optional Draw On Top
- Ready-to-use GTA V minimap export

---

## Requirements

- Blender 5.3+ (tested in 5.3.1)
- Sollumz 2.9.1 (tested)
- JPEXS Free Flash Decompiler

### JPEXS Free Flash Decompiler

https://github.com/jindrapetrik/jpexs-decompiler

### Potrace (included)

https://potrace.sourceforge.net/

### Works better with GTA Scene Rebuilder

https://github.com/Vakhrush/GTA-Scene-Rebuilder

---

## Installation

1. Download the latest release.
2. Open Blender.
3. **Edit → Preferences → Add-ons**
4. Click **Install...**
5. Select the ZIP archive.
6. Enable **GTA Minimap Maker**.

---

## Addon Settings

Open:

**Edit → Preferences → Add-ons → GTA Minimap Maker**

Configure the following options:

### Output Path

Select an existing directory for generated minimaps. With an empty **Output Path**, the addon uses the folder containing the `.blend` file, or Blender's working directory for an unsaved scene.

### JPEXS Folder

Folder containing **ffdec-cli.exe**. The bundled intEXAMPLE.xml skips the first conversion when the GFX, XML and local ffdec.jar match the bundled fingerprints (JPEXS 26.2.1). Otherwise the exporter regenerates XML in the temporary workspace.

Example:

```text
C:\Program Files (x86)\FFDec\
```

### Map Quality

Choose the resolution used to render each floor before vector conversion:

| Preset | Resolution |
| --- | --- |
| Low | 1024 × 1024 |
| Medium (default) | 2048 × 2048 |
| High | 4096 × 4096 |
| Ultra | 8192 × 8192 |

Higher values capture more detail but increase processing time. Enable **Manual** to enter a custom resolution in **Manual Quality** (minimum 1024). Manual mode is disabled by default.

### Author

Optional author name written into the exported GFX metadata.

### Minimap Colors

Configure **Entity Color**, **Shell Color**, and **Walls**. The Walls color is also used for automatic shell outlines and the solid background when enabled.

The same colors are available in the **GTA Tools → GTA Minimap Maker** panel, together with **Reset Minimap Colors**.

### Preview Minimap

In Solid camera view, choose **Floor Cameras → Preview Minimap**. A local browser tab shows the selected floor SVG at the current export settings. Scroll to zoom, drag to pan, double-click to fit and use Grid to toggle the transparency pattern. Blender reuses one temporary page. Preview needs Potrace but does not use JPEXS, the output directory or an existing GFX.

### Custom Paint

Select meshes, choose a color and click **Apply Color To Selected Meshes**. Drag Walls into Custom Paint to add a missing wall. For a patch over a rug, use the Shell color and enable **Draw On Top** before applying. The patch covers Entity without creating a Shell outline. Reapply with the checkbox off to return to regular color matching. Refresh reapplies saved paint to the meshes.

**Preferences → General → Color Tolerance** defaults to 3 per 8-bit sRGB channel (0 for exact RGB). The closest matching Walls, Shell or Entity color wins. Other colors export in Custom. Within Custom and Draw On Top separately, similar shades merge into the most frequent representative, with ties resolved by RGB order. Blender determines which surface is visible at each pixel within each of these two layers. Avoid exactly coplanar faces. Draw On Top always comes last.

**Sync Painted Colors With Palette** in Preferences → General defaults to on. Applying paint within tolerance of a palette color links that mesh to the matching slot. Changing the slot updates linked meshes and preserves Draw On Top. Turn sync off before applying a fixed color. Refresh older projects before changing their palette.

In Object Mode, press F3 in a 3D viewport for **Select Same Minimap Color** (active mesh and tolerance), **Select Draw On Top**, **Select Custom Painted**, or **Select Unassigned Objects** (no paint and no palette match).

**Preferences → General → Advanced Settings** includes **Straighten Shell Corners** (on by default) for small bevels and slight axis deviations. **Resolution Independent Walls** (on) computes the outline in world units using frame width and orthographic scale. Disable for legacy thickness.

### Potrace

**Parallel Vectorization** is enabled by default. Up to four Potrace processes trace masks from the same render. A single mask always uses one process. Interactive previews and exports require confirmation at 24 paint groups, 80 possible traces, 8192 pixels per side or 256 × 1024² total render pixels. Check **Don't show this again** to immediately disable this prompt for all previews and exports. Re-enable it in **Preferences → General → Show Long Export Warning**. Script execution remains synchronous.

Open **Preferences → Potrace** to adjust Turd Size (20), Alpha Max (1.0), Optimize Curves (on), Optimization Tolerance (2.0) and Turn Policy (Minority). **Reset Potrace Settings** restores only these five options. The default command is unchanged.

### Background

Expand the section and choose one of two mutually exclusive modes:

- **Automatically Create Walls from Shell** (default): adds an outward outline around the Shell geometry, filled with the Walls color. The outline is exported as filled vector geometry, not an SVG stroke. **Wall Thickness** controls its width and is available only in this mode.
- **Fill Background**: includes a solid background layer using the Walls color.

### Advanced Settings

These settings are applied when you click **Refresh Minimap Mode**:

| Setting | Default | Purpose |
| --- | --- | --- |
| Orthographic Scale Margin | 1% | Adds space around the geometry fitted into each camera. |
| Camera Clipping Margin | 1% | Adds a margin based on the detected floor height, accounting for the camera's actual Z position. |
| Camera Height Offset | 10% | Places the camera this percentage of the floor height below its upper boundary. |

### Automatically Hide Collisions

Enabled by default. Runs Sollumz **Hide Collisions** as the final scene operation of Refresh, after the cameras have been configured. If the operator is unavailable, the addon reports a warning.

### Hide doors

Enabled by default. An MLO entity's linked object and its children are hidden if either of these conditions applies.

- Its YTYP archetype has the **Normal Door**, **Garage Door**, or **Sliding Door** special attribute.
- It is assigned to a valid MLO portal and its **Static entity** flag is off.

### Keep Source SVG Files

Enabled by default. Keeps the numbered floor SVG files in `Sources/<MLO Name>/`. Disable it to remove only the current export's floor SVG files from that MLO's folder after a successful GFX build. Other interiors and legacy SVG files in the output root are left untouched. A render or GFX build failure preserves the previous export.

### Debug Info

Enable **Debug Info** and select the categories to write to the Blender system console.

| Category | Default | Output |
| --- | --- | --- |
| Scene & Floor IDs | On | MLO, rooms, floor IDs, cameras and visibility changes |
| Camera Setup | On | One summary per floor with Z ranges, position, clipping and orthographic scale |
| Floor Detection Details | Off | Collision surfaces, floor and ceiling candidates, and how floor limits were chosen |
| Render Layers | Off | Layer renders, PNG post-processing and custom paint colors |
| Potrace & SVG | Off | PBM masks, Potrace output, SVG processing and intermediate files |
| GFX & FFDec | On | GFX placement, FFDec output and the saved file path |
| Performance | Off | Floor and object counts, visibility changes, stage timings and total export time |

Enable **Debug Info → Performance** to compare exports in the Blender system console. PNG decoding, PBM generation and the active FFDec stages are timed separately. Timings accumulate across all floors. Total time covers the export workspace through publication, excluding camera checks. On cancellation, the console shows the stages reached before the failure.

On Windows the log includes Blender's working set before and after export and the process peak since Blender started. This peak includes earlier work in the same session and excludes child processes and GPU memory. Use fresh Blender sessions for comparisons.

Blender saves the category choices in the add-on preferences. Add-on warnings and export errors appear at any debug setting. Blender's own render and operator logs follow Blender's console settings.

---

## Workflow

### 1. Refresh Minimap Mode

Click **Refresh Minimap Mode** and use **Solid** viewport shading.

The addon:
- refresh attempts to use the selected MLO archetype, or the only MLO available. If automatic detection is unsuccessful, enter the name manually and refresh again.
- reads the FloorID values of all Rooms in the relevant MLO;
- sorts the unique FloorIDs and creates one minimap camera per detected floor;
- detects approximate floor heights from collision geometry and RoomID assignments;
- configures each camera's height, clipping, horizontal center, and orthographic scale independently;
- applies the optional door and collision hiding settings.

If MLO or Room data is unavailable, Refresh reports the reason and uses one default floor. Camera parameters that cannot be calculated remain unchanged; inspect the warnings before exporting.

---

### 2. Review Cameras and Prepare the Scene

Check the Camera View for every detected floor. Automatic height detection is approximate. For the highest floor, the addon can use a downward-facing ceiling surface or estimate the height from previously detected floors, with a warning when an estimate is used.

If needed, adjust camera position, **Orthographic Scale**, **Clip Start**, and **Clip End** manually. Running Refresh again recalculates the supported camera settings.

**Floor Cameras** appears after Refresh creates or links at least one floor camera for the current MLO. Expand the section and select a FloorID to adjust its mode. **Auto** uses the detected floor range. **Manual Z** lets you set the bottom and top of the visible range in world coordinates. Click **Apply Z Range** to update that camera, or run Refresh to apply the saved range and fit the frame. The section stays available after **Exit Minimap Mode** while the MLO has linked floor cameras. Camera links and manual ranges are saved in the `.blend` file.
For multi-floor interiors, adjust the cameras' Clip Start / Clip End settings if necessary to prevent lower floors from appearing in the camera view. If unwanted details appear in the final .svg file, it means the camera has captured geometry from the floor below, and you need to reduce the Clip End distance.

Use **Orthographic** cameras with zero **Camera Shift** and positive **Clip Start** below **Clip End**. Keep the original top-down orientation, including rotation around the vertical axis. Check parent transforms, delta transforms and constraints if Blender reports a world rotation error.

Use the arrows or the FloorID menu to switch between linked cameras. **View Camera** returns to the selected view. **Fit Camera** adjusts that floor's X/Y position and orthographic scale while keeping its height and clipping range.

Prepare the visible geometry and colors:

- Hide unnecessary props.
- Adjust Entity, Shell, and Walls colors.
- Use **Custom Paint** for helper meshes such as entrances, exits, or map icons. Use **Draw On Top** for corrections that must cover the regular layers.
- Expand **Export Settings** to adjust quality, manual resolution, background, shell wall thickness and source retention. These controls share the add-on preferences.

The floor camera renders Shell and Entity together for the Entity mask. Shell blocks props behind it even when X-Ray is enabled in the viewport. The separate Shell pass keeps the floor and its outline intact. Adjust Clip End for lower floors visible through openings.

Export reads the active 3D viewport's visibility and object colors once for all floors. Objects hidden with **H**, disabled in the viewport, or hidden by their collection stay hidden during layer rendering. Each layer is captured across all floor cameras before switching visibility. Empty layers are skipped. SVG stacking order is unchanged. Temporary visibility changes are restored after the last floor or on cancellation.

**Exit Minimap Mode** restores the active camera, resolution, shading, colors and visibility changed during preview. Saving a .blend temporarily restores these settings, then resumes preview. Camera links, manual ranges and paint assignments are saved. Use **Refresh Minimap Mode** after reopening. Saving during an active modal export stops the export before writing the scene, so temporary hidden layers are not stored.

---

### 3. Export

Click **Create GFX** in **Solid** shading and Camera View. Before rendering, the addon checks all floor cameras, the output folder and `ffdec-cli.exe` in **JPEXS Folder**. If Room FloorIDs have changed for the selected MLO, run **Refresh Minimap Mode** and review the cameras again. These camera and viewport checks also apply to **Export SVG Only**.

Keep **MLO Name** filled in. **Export SVG Only** saves all numbered floor SVGs without running JPEXS. **Export Current Floor SVG** in **Floor Cameras** updates just the selected floor. Both preserve the GFX and use the original JPEXS filenames in `Sources/<MLO Name>/`. With a blank name, SVG export uses the last active camera group's folder or `Sources/` for unnamed legacy cameras.

The panel shows the current floor, stage and progress. Use **Cancel Export** or **Esc** to stop before publication and keep previous files. An individual render or image conversion must finish before Blender can process the request. **Open Export Folder** opens the project output. The adjacent image icon opens the current MLO's SVG folder.

For each active floor, the addon renders layers with objects and reads each PNG into a packed PBM mask. Potrace traces masks with visible pixels. **Fill Background** creates a solid SVG layer directly, and the automatic shell outline can be generated without a separate walls render. JPEXS imports the merged floor SVGs into the GFX template and applies the MLO name, hash, scale, and placement.

Standard 8-bit RGB and RGBA PNGs are read in 128-row bands using OpenImageIO bundled with Blender 5.3. No extra installation is required. For 16-bit images, interlaced PNGs or builds without OpenImageIO, Blender decodes the full image to preserve its handling of color and alpha. Large renders still require sufficient graphics and system memory.

Only cameras corresponding to the current detected FloorIDs are used. Older unused minimap cameras are not exported.

Each floor needs a traced contour in Shell, Entity, Walls or Custom Paint. **Fill Background** alone cannot satisfy this check. If a floor is empty, the entire export stops before replacing any previous SVG or GFX files. Check the reported floor's camera position, clipping range and object visibility.

If a render layer fails, **Create GFX** reports the floor, layer, and failing step. It restores the active camera and render settings on completion or cancellation.

The addon checks for the bundled Potrace executable before rendering. Each Potrace call has a 120-second limit. FFDec has 60 seconds for each XML conversion and 180 seconds for **Import Shapes**. On Windows the panel accepts cancellation while these tools run. Cancellation or timeout stops the tool and its child processes, including any JVM it launched. Direct script calls using the default execution context remain synchronous.

---

## Output

Files are written into a `Minimap_<blend filename>` subfolder of **Output Path** (`Minimap_Untitled` for an unsaved scene).

The output contains:

- `int<hash>.gfx` — the finished minimap;
- `Sources/<MLO Name>/` with numbered floor SVG files when **Keep Source SVG Files** is enabled.

For manual **JPEXS → Import shapes**, select the individual interior folder, for example `Sources/mlo_police/`. Keep the numeric filenames unchanged. Automatic GFX builds import only the current export's shapes from a temporary directory. If you removed floors since the previous export, check for older SVGs before a manual import.

SVG filenames follow the FloorID, including when some FloorIDs are absent:

| FloorID | SVG filename |
| --- | --- |
| -1 (basement) | `1.svg` |
| 0 | `3.svg` |
| 1 | `5.svg` |
| 2 | `7.svg` |
| 3 | `9.svg` |

Without a basement, `1.svg` is used temporarily for template import and removed afterward. PNG previews are no longer generated; temporary raster layers are removed after processing. With **Keep Source SVG Files** disabled, a successful export into a clean output folder leaves only the GFX file.

For more detailed information about the add-on, read [How it works](How_it_works.md) or [Как это работает](How_it_works_RU.md).

---

## Support

If GTA Minimap Maker has been useful for your projects and saved you time, you can support its future development.

➡️ See [DONATE.md](DONATE.md)
