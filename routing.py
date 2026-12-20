"""Local, advisory routing. No environment scanning, MCP connections or execution."""
import re

# App names and aliases | candidate server IDs | native path | result check
_PROFILES = """
Photoshop,Adobe Photoshop,PS|photoshop|UXP or scripting on a copy|Reopen PSD and inspect layers, masks and the composite
Illustrator,Adobe Illustrator|illustrator|Illustrator scripting|Check artboards, editable paths, spot colors and PDF
After Effects,Adobe After Effects,AE|after-effects-mcp|ExtendScript or aerender|Read composition settings and inspect rendered frames
Premiere Pro,Premiere,Adobe Premiere Pro|premiere-pro|Premiere scripting or interchange XML|Reopen timeline and check cuts, links and audio sync
InDesign,Adobe InDesign|indesign|Document scripting|Preflight links, bleeds, fonts and overset text
Lightroom,Adobe Lightroom|lightroom|Catalog export or SDK|Check adjustments on a sample and preserve originals
Adobe Express|adobe-express|Dedicated editor integration|Inspect editable elements and exported preview
Acrobat,Adobe Acrobat,PDF|acrobat pdfcraft|PDF library or Acrobat automation|Render affected pages and check text, fields and page boxes
Figma|figma|Plugin API or REST for supported reads|Inspect node tree and rendered frame
Canva|canva|Design integration|Check design ID, page count and preview
Gamma|gamma|Presentation integration|Inspect card order and exported slides
Picsart|picsart|Image integration|Inspect output size and alpha
GIMP|gimp|Batch mode or plug-in|Open XCF and verify layers
Krita|krita|Python plugin or export CLI|Reopen KRA and inspect alpha
Inkscape|inkscape|Inkscape CLI|Inspect SVG paths and page bounds
Scribus|scribus|Scripter|Preflight SLA and proof the PDF
darktable|darktable|darktable-cli|Check sidecar and output color
Blender|blender|Background Python on a copy|Reopen the scene and render a frame
AutoCAD,AutoCAD LT|autocad-mcp|Supported CAD automation or DXF inspection|Check units, layers, dimensions and plot
FreeCAD|freecad|FreeCAD Python|Recompute model and inspect constraints
Material Maker|material-maker|Project export|Check graph and channel maps
ArmorPaint|armorpaint|Native project workflow|Inspect seams, UVs and exported masks
Unreal Engine,UE5|unreal|Editor Python or commandlet|Check assets, map load and build log
Unity|unity|Editor batch mode|Inspect console and test scene
Godot|godot|Headless project CLI|Open a scene and run a test
Game pipeline|game_pipeline|Engine-specific automation|Validate build and run a scene
DaVinci Resolve,Resolve|davinci-resolve|Resolve scripting API|Check active project, timeline rate and rendered audio
FFmpeg,ffprobe|ffmpeg|ffprobe and ffmpeg CLI|Decode output and compare streams, rates and duration
REAPER,ReaScript|reaper|ReaScript or isolated project render|Verify project, tracks, active FX, render bounds and stereo output
FL Studio,Fruity Loops|fl-studio|Native project export or MIDI and aligned WAV exchange|Check tempo map, bar one, stem lengths and mixer routing
Ableton Live|ableton|Supported Live integration or stem exchange|Check project tempo and clips
LMMS|lmms|Project render CLI|Check instrument load and waveform
Audacity|audacity|Opt-in scripting interface or macro|Check selected track, rate and exported duration
Excel,Microsoft Excel,XLSX|excel-mcp|COM for live workbooks or file library on a copy|Reopen and check formulas, values, charts and sheet names
Word,Microsoft Word,DOCX|word-mcp|COM or document library|Reopen and check styles, pagination and tables
PowerPoint,Microsoft PowerPoint,PPTX|powerpoint|COM or slide library|Render slides and inspect editable objects
LibreOffice,Calc,Writer,Impress|libreoffice|Headless conversion or UNO|Check pagination and format fidelity
Docling|docling|Document parser CLI|Check page and table extraction
Google Drive|google-drive|Drive API|Verify file ID, revision and permissions
Google Docs|google-docs|Docs API|Verify document revision and text
Google Sheets|google-sheets|Sheets API|Read back cell ranges and formulas
Google Slides|google-slides|Slides API|Check slide IDs and preview
Google Calendar|google-calendar|Calendar API|Check timezone and event ID
Gmail|gmail|Mail API, draft by default|Verify draft ID and recipients before authorized send
GitHub|github|Git or GitHub CLI|Read back remote head or PR ID
Git,files,build|git|Local CLI|Inspect diff and test results
VS Code,Visual Studio Code|vscode|Editor CLI or workspace API|Check target file and diagnostics
Browser,Edge,Chrome,Firefox,Chromium|hub-browser playwright-mcp|Dedicated agent profile or isolated browser session|Check origin, tab and resulting page state
ComfyUI|comfyui|Local workflow API|Check job ID, output and workflow
Hugging Face|hugging-face|Hub client|Check revision and artifact metadata
Studio,Pipeline Hub|pipeline-hub pipeline-hub-chat|Inspect the host tool catalog|Verify job, artifact and revision
PhotoCraft|photocraft|Raster CLI|Reopen PSD and check layers
VectorCraft|vectorcraft|SVG CLI|Inspect editable paths and PDF export
DesignCraft|designcraft|Layout CLI|Check page boxes and links
PdfCraft|pdfcraft|PDF CLI|Render pages and inspect fields
LightCraft|lightcraft|Photo CLI|Check batch size and color
EffectCraft|effectcraft|Motion CLI|Inspect keyframes and alpha
FilmCraft|filmcraft|Timeline CLI|Check edit boundaries and rendered frames
TextureCraft|texturecraft|Texture CLI|Inspect UVs and baked PBR channels
MaterialCraft|materialcraft|Material CLI|Inspect node graph and exported maps
AniCraft|anicraft|Animation workflow|Inspect timing and playback
SoundCraft|soundcraft|Audio CLI|Decode the bounce and compare channels
GridCraft|gridcraft|Spreadsheet CLI|Reopen and evaluate formulas
DeckCraft|deckcraft|Slide CLI|Inspect slides and editable objects
WordCraft|wordcraft|Document CLI|Check page flow and styles
CadCraft|cadcraft|DXF CLI|Check units and entities
FigCraft|figcraft|Layout CLI|Inspect components and exports
Windows,computer-control|computer-control|Leased UI Automation|Observe fresh state and release the lease
"""


def key(name):
    return re.sub(r'[ _-]+', '-', name.strip().casefold())


def profiles():
    for line in _PROFILES.strip().splitlines():
        labels, servers, native, verify = line.split('|')
        name, *aliases = labels.split(',')
        yield dict(app=name, aliases=aliases, candidates=servers.split(), native=native, verify=verify)


PROFILES = list(profiles())
BLOCKED = {'windows-mcp', 'yandex-browser'}
GUIDE = ('Confirm the specific tool, target and permission with a read-only check. '
         'For interactive writes reserve the exact window. Stop on any guard refusal. '
         'Never use raw desktop input or a personal browser profile.')


def route(app='', available_mcp=None):
    """Treat IDs as data. Unknown servers require an exact client-provided match."""
    if not isinstance(app, str) or len(app) > 160:
        raise ValueError('Expected a short application name')
    if available_mcp is not None and (not isinstance(available_mcp, list) or
            len(available_mcp) > 1024 or any(not isinstance(s, str) or not re.fullmatch(
                r'[A-Za-z0-9._-]{1,128}', s) for s in available_mcp)):
        raise ValueError('Pass server IDs only')
    if not app.strip():
        return dict(ok=True, profiles=[p['app'] for p in PROFILES], guidance=GUIDE)
    target = key(app)
    if target in BLOCKED:
        return dict(ok=False, error='UNGUARDED_ROUTE', guidance=GUIDE)
    servers = {s.casefold(): s for s in available_mcp or []}
    profile = next((p for p in PROFILES if target in
                    {key(a) for a in [p['app'], *p['aliases']]}), None)
    if not profile:
        profile = next((p for p in PROFILES if target in {key(s) for s in p['candidates']}), None)
    if not profile:
        profile = dict(app=app, candidates=[app] if app.casefold() in servers else [],
                       native='Inspect supported API, CLI or documented scripting first',
                       verify='Read back the target state or reopen the artifact')
    matched = [servers[s.casefold()] for s in profile['candidates'] if s.casefold() in servers]
    return dict(ok=True, **profile, matched=matched, inventory_supplied=available_mcp is not None,
                next_step='inspect_tools' if matched else 'check_native_capabilities',
                guidance=GUIDE)
