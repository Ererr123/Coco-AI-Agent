# Making Coco in VRoid Studio

VRoid Studio is a free character creator: sliders, presets and colour pickers, no drawing needed. Her window
does the moving, blinking, faces and lip sync itself, so all you make in VRoid is how she looks.

Save often (File > Save): the `.vroid` file is your editable project, and the `.vrm` you export is what her
window loads.

## How she's made now (2026-12-14)

She's built in VRoid Studio 2.17.1 from VRoid's own parts plus free items from Booth (https://booth.pm):
hair, a spring coat with a fitted black turtleneck, trousers, pearl earrings, and piercings painted onto her
skin and mouth textures. Booth items are personal-use only and their licences forbid passing them on, so they
and her project never go in the repo. They live in the VRoid Studio folder.

Claude can drive VRoid through [vroidstudio-mcp](https://github.com/drew-codes-things/vroidstudio-mcp) (MIT),
a plugin that runs inside VRoid Studio under the BepInEx 6 mod loader and takes commands on
`127.0.0.1:17891` only. Claude Code has it as the `vroid` MCP server (local to this project). It can import
custom items and edit texture layers; it can't reach VRoid's Accessories section.

To change her:

1. Open her `.vroid` project, change what you like, save.
2. **Camera/Export > Export as VRM**, **VRM 1.0**, title **Coco**, permissions "only the author". A moderate
   polygon or material reduction is fine: a lighter model leaves more of the GPU for her language model.
3. In her window, click **Add her 3D model (.vrm)** and pick the file, or copy it to
   `src/loop/ui/avatar/coco.vrm` yourself. That folder is git-ignored.
4. **Close VRoid Studio.** It shares the GPU with her model: left open, it takes about 1 GB of video memory
   and her replies get two to ten times slower.

Her window adds a few things on top of the model when she loads:

- `src/loop/ui/look.js`: drawn-style shading, ink outlines, the lights, and her faces (smirk, grin, think,
  curious), made from VRoid's own face shapes.
- `src/loop/ui/accessories.js`: a small silver ring in her left ear and a faded crescent-moon tattoo inside
  her left wrist, with her sleeves pushed up so it shows.
- `src/loop/ui/avatar.js`: her pose, breathing, weight shifts, glances, blinking, talking gestures and lip
  sync.

To remove the plugin, delete `winhttp.dll`, `doorstop_config.ini`, `.doorstop_version`, `changelog.txt`, and
the `BepInEx`, `dotnet`, `i18n` and `labels` folders from the VRoid Studio folder.

## Finding items on Booth

Search "VRoid" plus the item, e.g. "VRoid coat", "VRoid earrings", "VRoid hair". Many items are free and
import straight into VRoid Studio (`.vroidcustomitem`). **Check each item's licence:** personal use is
usually fine; avoid anything that forbids modification. Some items are only textures: they go on a VRoid
part with the texture editor instead.

## If something looks off

| You see | Try |
|---|---|
| Head cut off or too small | Tell Claude: the framing in `ui/avatar.js` is set by the head bone's height |
| Arms poke out or go through her body | The arm angle in `ui/avatar.js` (`1.22`) suits VRoid's default shoulders. It can be tuned per model |
| Mouth barely moves when she talks | Raise the multiplier in `window.mouth_open` (`* 7`) |
| Her faces look wrong on a new model | The face shapes are in `FACES` in `ui/look.js` |
| She's too dark or too bright | The lights in `addLights` in `ui/look.js` |
| Window feels slow, or her replies do | Close VRoid Studio; lower the polygon and material count in the export |
