# How the addon works

- Processes each mask with Potrace. Adjust tracing in **Preferences → Potrace** and color matching in **Preferences → General → Color Tolerance**.

I created the `.gfx` template based on a multi-floor interior. In the template, the values that need to be changed and the sprite bounds have been adjusted to make it as versatile as possible.

This addon applies the sprite's scale and position over the template bounds. Everything works correctly in all the newly created interiors I have tested. Incorrect minimap scale or positioning is more likely to be an exception with certain interiors.

When you first use the addon, specify the path to JPEXS and the output path for `.gfx` files in the settings. If the output path is empty, the `.gfx` will be saved in the project folder.

In the addon panel, click **Refresh minimap**. The addon will automatically do the following:

- Switch the view to shade, recolor all entities to the prop color used on vanilla GTA minimaps, change the viewport background to the wall or background color used on GTA minimaps, and try to find the shell through Sollumz and color it as well. Cavity and shadows will be disabled, and the lighting will switch to flat to match GTA minimaps as closely as possible.
- Hide collisions through Sollumz. **Hide doors** hides objects linked to MLO entities whose archetype has **Normal Door**, **Garage Door**, or **Sliding Door**, and objects linked to entities attached to a valid portal with **Static entity** turned off. Both options are available in the add-on preferences.
- Find the MLO and fill in **MLO name** automatically. If this does not happen, enter it manually and click **Refresh minimap** again.
- Analyze the Rooms in the YTYP in Sollumz and count the floors.
- Create cameras according to the number of floors and position them at the appropriate floor heights. Height calculation uses the detected MLO: collision materials attached to Rooms (and Rooms are, of course, associated with floors) are used to identify surfaces and calculate the distance between them. An average is used if the interior has changes in elevation. If the height of a floor cannot be calculated, the height of already known floors is used as a last resort.
- Use the floor heights to set the cameras' **Clip Start / Clip End** with a small margin, which you can adjust in the addon settings if needed. These limits also control how far the camera sees through openings.
- Automatically center each camera on the visible MLO geometry and adjust its **Orthographic Scale** to the MLO bounds with a small margin, which you can also adjust in the addon settings.

Use the arrows or FloorID menu in **Floor Cameras** to switch floors. **View Camera** returns to the camera view. **Fit Camera** adjusts framing while preserving height and clipping.

**Preview Minimap** opens the selected floor SVG in a local browser tab without publishing files. **Export Current Floor SVG** updates one floor. **Export SVG Only** saves all floors. Keep **MLO Name** filled in so the numbered SVGs go into the correct interior's folder for JPEXS. Both actions preserve the GFX. Use **Cancel Export** or **Esc** to stop. Blender processes cancellation after any active render or image conversion finishes.

Click **Create GFX** to run the full export. Each layer is rendered across all floor cameras before moving to the next layer. The final stacking order is independent of render order.

- Captures Shell alone to preserve its full footprint and wall outline. A second view with both Shell and Entity supplies only the visible prop pixels. Solid floors hide props beneath them. Props visible through openings remain in the map unless clipped. Custom and Draw On Top keep their own passes.
- Traces each mask with Potrace. Change its settings in **Preferences → Potrace**.
- Combines the resulting `.svg` files into a single `.svg`, coloring the internal layers with the specified colors.

The layers inside the `.svg` follow a set order with some conditions, but the general principle is: background first, then shell, entity, walls (optional), Custom, then Draw On Top. Each paint layer preserves multiple shades and uses camera visibility to resolve overlaps. The walls layer contains all objects painted in the walls color, as well as the shell outline converted to ordinary vector geometry if that background method is selected in the settings.

- Each `.svg` is given its corresponding name: `1`, `3`, `5`, `7`, `9`.
- The exporter reads the bundled `intEXAMPLE.xml` for the matching JPEXS build, with a fresh conversion from `intEXAMPLE.gfx` as fallback.
- The addon hashes **MLO name** and inserts it into the corresponding `.xml` fields. In the JPEXS graphical interface, this is **frame 2 → FrameLabel** (`name: "INT*"`), where the asterisk stands for the hashed name. It is also inserted into **ExporterInfo** (`int*`). In **ExportAssets**, MLO name is inserted without hashing. The current modification date and an author/publisher entry are added to **Metadata** (you can change this entry in the addon settings).
- The child scale and transform of the sprites are adjusted in the `.xml` according to a formula, depending on the number of floors (see `update_gfx_xml` in `gfx_builder.py`). Sprite 1 is the basement (`floorId -1`), sprite 3 is floor zero (`floorId 0`), and so on up to sprite 9, which is the third floor (`floorId 3`). The parent **BOUNDS SCALE** in the template is `20480`. Each camera's orthographic scale is converted to internal units, as are its X and Y coordinates. This offsets the sprite relative to its pivot in its own units, just as your MLO interior is offset from the world origin in Blender.
- JPEXS builds the finished `intEXAMPLE.xml` into a `.swf`, and the `.swf` is renamed to `.gfx`.
- The generated `.svg` files are imported into `intEXAMPLE.gfx` without **UPDATE BOUNDS**.
- `intEXAMPLE.gfx` is renamed to `int***.gfx`, where the asterisks stand for the hashed MLO name.
- Temporary files are deleted from the same folder.

You can edit the source SVGs in Inkscape or another vector editor. Keep the numeric filenames unchanged. For **JPEXS → Import shapes**, select the folder for the specific interior under `Minimap_<blend filename>/Sources/<MLO Name>/`.

**Important:** do not use **Import shapes → Update bounds** when importing.

## Preparing a minimap in Blender

You can adjust **Minimap Colors** in the addon panel in Blender.

In Blender itself, you can use primitives and simply hide unnecessary props to get the minimap quality you want.

I recommend saving the project before making changes to the scene.

Adjust **Clip Start / End** in the camera settings if outlines of props from lower floors are still visible.

If your MLO interior is very large and props look blurry (like blobs), try selecting Ultra quality in the addon settings or entering higher values manually. Keep in mind that the higher the value, the longer Blender will take to render and vectorize the layers.

For an example of creating a minimap with my addon, follow the link:

Enjoy!
