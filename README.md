<a href="https://yisusap05.github.io/Alidade/"><img src="docs/alidade.webp" alt="Alidade: drag any file, drop it on what you need. Click to try it on the web." width="100%"></a>

# Alidade

**Every file, one turn away.** [Try it on the web](https://yisusap05.github.io/Alidade/) or [download it for Windows](https://github.com/yisusap05/Alidade/releases/latest).

A Windows desktop app that converts files between office formats, images, PDF, audio, video, markup, data, subtitles, maps, 3D models, fonts and CAD drawings. It comes with a **wheel** that opens next to the cursor while you drag files, like the arm of the surveying instrument it is named after: turn it and point at what you need.

> **On Mac or Linux?** Alidade is only for Windows for now. [Want it on yours? Let us know!](#want-alidade-on-mac-or-linux)

> **Your files stay on your PC.** No uploads, no account, no ads, no tracking. The code is open, so nobody has to take our word for it: [what it does and doesn't do](#privacy-and-security).

## Install

1. Download **Alidade-Setup** from the [Releases page](https://github.com/yisusap05/Alidade/releases/latest) (about 97 MB). Later updates only download what changed, usually around 4 MB.
2. Open it. The installer isn't digitally signed yet, so Windows may say it “protected your PC”: click **More info** and then **Run anyway**.
3. It doesn't ask for administrator rights. Your files are converted on your PC and never uploaded. See [Privacy and security](#privacy-and-security).

Video, audio and a few other formats need a free extra program. So do Word, Excel and PowerPoint files if you don't have Microsoft Office or LibreOffice. Those options have a **↓**: the first time, it installs itself and the conversion carries on.

## The window

![The window, with the pages of a PDF and what can be done with it](docs/window.png)

Drop files anywhere. Their pages show up on the left, the file itself in the middle, everything you've opened along the bottom, and what you can do with it on the right.

- Pick a format, switch on the tools you want first (searchable, compress, grayscale...) and press the button: they run in order, in one go.
- **See all options** lists everything for that kind of file by topic, with a search box where you can also type what you need. Drag your favorites to the main panel.
- Images and file links dragged from a web page work here too.
- Select several files with Ctrl or Shift to convert them together.
- **Binder** and **Search** are described below. **Automate** has recipes, watched folders, one-click conversions and presets. **History** opens, finds or reuses any result.
- **Settings > Themes** has 16 themes, light, dark and glass, each with a choice of accent colors. The wheel can wear a different one from the window.

## The wheel

![The wheel, as it opens and with the formats for a photo](docs/wheel.png)

Alidade stays in the system tray. There are four ways to call the wheel:

| How | What to do |
| --- | --- |
| Ctrl + drag | Drag files and hold Ctrl |
| Shake | Drag and shake the mouse from side to side, no keyboard needed |
| Ctrl + Alt + C | Uses what's selected in File Explorer; if nothing is, what you copied or a screenshot |
| Right-click | “Convert with Alidade” (in Windows 11, under “Show more options”) |

The key, the shortcut, the right-click entry and starting with Windows are all set in **Settings > Wheel**.

It also works with images and file links dragged from your browser: they are converted and only the result is left in Downloads. If you copied a link to a file, Ctrl + Alt + C does the same.

It opens with the topics (Convert, Pages, Text, Protect, Share...). Pick one and its options unfold beside it, while a thin ring keeps the other topics one click away.

- While dragging, pause over a topic to open it and drop on an option to convert. The outer ring offers variants (quality, size...).
- Drop on a topic or in the center to keep the wheel open.
- To go back to the topics, click the center or press Esc; while dragging, return to the center. The mouse wheel or Tab goes through the topics.
- Click the center when all the topics are showing to open the same files in the window.
- Type to search (`webp`), press 1–8 to choose and Enter to repeat the last action.
- Right-click an option to keep it in Favorites.
- When it's done: open, show in folder, copy, keep converting or undo. You can also drag the result out from the center.

You can also type what you want: `under 2 MB and as PDF`, `no background and bigger`. Spanish works too.

The original is never modified, and existing files are never overwritten.

## Features

![A binder: drawings, calculations, documents and photos that become one PDF](docs/binder.png)

- **Fits here**: when a program or a website opens its window to choose a file, a small card comes up beside it. Give it any file, or one of your latest, and it goes in as the kind that window takes and, if you ask, under a maximum size. You press Open. It never presses anything for you, and you can turn it off for one program or for all of them.
- **Binder**: a whole project in one PDF. Drop drawings, calculations, Word, Excel and photos, put them in sections, and get a cover, clickable contents, page numbers, your signature and, if you need it, a maximum size. It remembers the project: when a file changes it tells you, and one button makes the PDF again. Or switch on **Update by itself**: save a file in its own program and the PDF is made again, also with the window closed.
- **Review**: a last look at a PDF before handing it in. It finds blank, repeated and sideways pages, blurry pictures, empty boxes, "Error! Reference source not found", hidden notes and your name in its properties, and saves a copy with what you choose put right.
- **Shelf**: a small card at one side of the screen where you leave files from several folders or websites, and then do something with all of them at once.
- **Search inside your files**: type `invoice march` and see which PDF, Word, Excel, slide, drawing or photo says it, and on which page. You choose the folders. The index stays on your PC, and it is only updated while the window is open.
- **Recipes**: several steps in a single click. Create them on their page or at the end of a chain of conversions.
- **PDF pages at a glance**: drag pages to reorder them, rotate, delete, duplicate, split, extract, number and mix in other PDFs and photos, all with undo. Scans become searchable, and PDFs become PowerPoint slides whose text, tables and photos you can edit.
- **Photo studio**: crop (in a circle too), straighten, light and color (RAW too), arrows, text, numbered marks, highlighter and pixelation in one window. Nothing is final until you save.
- **Clean scan**: a photo of a paper turns into a straight, shadow-free, searchable PDF.
- **Details**: see, change or erase what a photo, PDF, Office file, song or video says about itself (title, author, date, location, camera...), without recompressing it.
- **With preview**: sign PDFs, redact private data (it is truly deleted; optionally with a password to unredact it later), trim video and audio, and find duplicate photos.
- **AI on your PC**: upscale photos, remove backgrounds and turn speech into text or subtitles. The last two download their model the first time.
- **Phone**: send and receive files over Wi-Fi by scanning a code, with nothing to install on the phone. It uses plain HTTP inside your local network, so don't use it on public Wi-Fi.
- **Work**: measurements of CAD drawings in Excel, comparison of two versions of a PDF or drawing, and invoices or receipts to Excel. Always double-check the figures.
- **Documents and office**: PDF ↔ DOCX/XLSX/PPTX/JPG/PNG, DOC/DOCX/ODT/RTF/TXT, XLS/XLSX/ODS/CSV, PPT/PPTX/ODP. Visio diagrams (VSDX) and ODG drawings to PDF, PNG and JPG.
- **Images**: JPG, PNG, WEBP, AVIF, BMP, GIF, TIFF, SVG, PSD and more; also to PDF, DOCX, XLSX and PPTX. Reads and writes HEIC (iPhone) and develops camera RAW (DNG, CR2, CR3, NEF, ARW...).
- **Audio and video** (FFmpeg): MP3, WAV, FLAC, AAC, OGG, OPUS, WMA, M4A, AIFF, MP4, AVI, MKV, MOV, WMV, FLV, WEBM, MPEG and 3GP; audio extraction from video.
- **Markup** (Pandoc): Markdown, HTML, LaTeX, reStructuredText, Org, AsciiDoc, DOCX, ODT, RTF, TXT and EPUB.
- **Data, subtitles, maps, 3D and fonts**: JSON, YAML, TOML, XML, CSV, SQLite; SRT, VTT, ASS; GPX, KML, KMZ, GeoJSON, Shapefile and GeoPackage; STL, OBJ, PLY; TTF, OTF, WOFF, WOFF2.
- **Surveying and maps**: put a UTM drawing or a table of survey points on Google Earth, or save it as a Shapefile, GeoPackage or DXF. Works with UTM, latitude/longitude and most `.prj` files; older datums such as NAD27 are refused instead of landing in the wrong place.
- **Fix dates**: for a camera with the wrong time. Set the right one for a single photo and the rest move with it.
- **Mathcad worksheets**: Mathcad Prime files (`.mcdx`) to PDF, PNG and JPG, with the Mathcad Prime you already have.
- **Mail, contacts and calendars**: emails (`.eml`) and Outlook messages (`.msg`) to PDF, HTML or text, with their attachments in a folder. Nothing in the email is loaded from the internet. Contacts (`.vcf`) and calendars (`.ics`) to Excel, CSV and other tables.
- **Illustrator** (`.ai`) to PDF, SVG, PNG and JPG, if it was saved with its PDF copy, which is the usual.
- **CAD drawings**: DXF to PDF, PNG and SVG, and DWFx to PDF, PNG and JPG. DWG too, with the AutoCAD you already have (not the LT version; its window is never opened) or, without it, with LibreDWG. Saving as DWG needs AutoCAD.
- **Creative**: lithophane and 3D relief from a photo, ASCII art, collage, contact sheet, complete favicon, color blindness simulation, spectrogram, highlighted code screenshots and audiobooks.
- **Before sending a PDF**: *No traces* removes its author, notes, attachments and scripts, and *As pictures* leaves pages whose text can't be copied.
- **Tools**: compress, resize, remove metadata, read text and QR codes, merge and split PDFs, remove silences, SHA-256, and make or open ZIP and 7Z; also opens RAR, TAR, GZ, XZ, ISO and CAB.
- **Watch folders**: folders whose new files are converted automatically.
- **Command line**: `python main.py --convert file format`; it also takes a tool (`img-lithophane`).

## Requirements

- 64-bit Windows 10 or 11. Nothing else: the installer brings everything Alidade needs to run.

## Want Alidade on Mac or Linux?

**[Let us know!](https://github.com/yisusap05/Alidade/issues/new?template=platform.yml)** Alidade is only for Windows for now, because the wheel, the right-click menu and *Fits here* are made for it. Where it goes next depends on who asks: tell us your system and what you would use it for, or give a thumbs up to somebody who already did.

## Engines

Some formats need an extra program. **Settings > Engines** shows what you have and installs what's missing.

| Engine | Formats | Where it comes from |
| --- | --- | --- |
| Pillow | Images | Included |
| PyMuPDF | PDF to images/XLSX/PPTX | Included |
| pdf2docx | PDF to DOCX | Included |
| LibreOffice | Office, PDF | From the app (376 MB). Microsoft Office is used for most of these formats if LibreOffice is missing |
| FFmpeg | Audio and video | From Engines |
| Pandoc | Markup and EPUB | From Engines |
| IS-Net | Remove background | Downloaded on first use (179 MB) |
| Whisper | Speech to text | Downloaded on first use (157 MB) |
| Calibre | MOBI, AZW3 and FB2 | [Its own installer](https://calibre-ebook.com/download_windows) |
| Ghostscript | EPS and PostScript | [Its own installer](https://ghostscript.com/releases/gsdnld.html) |
| AutoCAD | DWG | Your own license |
| Mathcad Prime | MCDX | Your own license |
| LibreDWG | Opening DWG without AutoCAD | From the app (12 MB) |

**Settings > General** can save your theme, wheel, recipes and options to a file and bring them to another PC. Settings live in `%APPDATA%\Alidade\config.json`, and downloaded engines in `%APPDATA%\Alidade\engines\`.

To uninstall, use Windows' own list of apps. It removes the engines it downloaded, and asks before deleting your settings, history and binders.

## Privacy and security

There is no server behind Alidade. Nobody, its author included, receives your files, their names or any record of what you do.

### When it goes online

| When | What for | What is sent |
| --- | --- | --- |
| Once a day | To ask GitHub for the latest version. Turn it off in **Settings > About** | An ordinary request, with nothing about you or your files |
| You install an engine | To download it from its project's page. It is a fixed version, and it isn't used unless its SHA-256 matches | The same |
| You drag something from a website | To save that picture or file | The same, to that website |
| You convert a web page, Markdown or similar | The pictures, styles and pages it includes from elsewhere are fetched, as when opening it in a browser. To PDF, it is Microsoft Edge that opens it, so its scripts run too. Don't convert pages you wouldn't open | The same, to the sites it links to |

As with any website, whoever answers sees your IP address. **Phone** never leaves your Wi-Fi: it works only while its window is open, and needs the code on the screen. Problem reports and format requests open in your browser, and nothing is sent until you read them and send them yourself.

The programs it relies on, such as Microsoft Office, AutoCAD, Mathcad or Edge, follow their own privacy settings.

### What it looks at on your PC

- **The mouse and three keys.** To know when to open the wheel, it checks the mouse and whether Ctrl, Alt or Shift are down. It doesn't record what you type, and there is no keyboard hook.
- **Windows for choosing a file.** For **Fits here**, it notices when one opens and reads which formats it takes. Turn it off in **Settings > Wheel**.
- **What you've selected or copied**, only when you press the shortcut or paste.
- **The folders you choose** for **Search**, **Watch folders** and **Binder**. No others.

### What it keeps

Everything is in `%APPDATA%\Alidade`, on your PC. Work in progress goes to Windows' temporary folder and is deleted afterwards.

- Your settings, signature and binders.
- The history: the names, places and results of your latest conversions.
- The search index, which holds the text of the files in the folders you chose. Like the files themselves, it isn't encrypted.
- What is on the Shelf, a diary of when the app opened and why it closed, and the technical details of its last failure, to help if you report it.

You can clear the history and the index from their pages.

### What it does to your PC

It never asks for administrator rights. It adds itself to the right-click menu and to the programs that start with Windows; you choose both when installing, and can change them in **Settings > Wheel**. It never changes your original files, and nothing is updated until you press the button.

### Check it yourself

All the code is here. What connects to the network is in four files: [`engines.py`](alidade/engines.py), [`update.py`](alidade/update.py), [`web.py`](alidade/web.py) and [`phone.py`](alidade/phone.py). [A test](tests/test_privacy.py) fails if another one starts to.

The installer isn't signed yet, so Windows can't tell you who made it. Download it only from the Releases page here, where GitHub shows the SHA-256 of each file. If you prefer, [run it from the source code](#running-from-source).

Like any free software, it comes without warranty. If you find a security problem, please [tell us in private](SECURITY.md).

## A format is missing

If Alidade can't convert a file, closing the wheel brings up a card that asks what you need it as. It opens a [format request](../../issues/new?template=format_request.yml) already filled in, which you read and send yourself. It only carries the two formats, such as `.sldprt → STEP`: never your file, nor its name. *Don't ask again* silences that format; **Settings > General** brings it back.

## Help and feedback

**Help**, at the top of the window, has quick answers and a place to report a problem or suggest an idea, in any language. It opens a form on GitHub already filled in, which you read and send yourself. File names, folders and your user name are left out of the technical details, and you see them before sending anything.

## Running from source

This is only for those who want to read or change the code. It needs Python 3.11 or later.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

`Alidade.bat` does the same without a console window. With `--background` it starts in the tray only.

To convert from the command line:

```powershell
.\.venv\Scripts\python.exe main.py --convert "C:\path\to\file.jpg" png
```

## Development

Contributions are welcome: [how to help](CONTRIBUTING.md). Everything in the code is in English, except for the Spanish vocabulary the app understands: typed phrases (`alidade/phrases.py`) and invoices (`alidade/tools/invoices.py`).

```powershell
pip install -r requirements-dev.txt
```

Tests convert real files; those that need FFmpeg or Pandoc are skipped if they're missing:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

To package it, run `build.bat`: it leaves the program in `dist\Alidade\` and, with [Inno Setup 6](https://jrsoftware.org/isinfo.php), two installers in `installer\`, which don't ask for administrator rights. LibreOffice isn't bundled: the app downloads it when it's needed. The version number is only changed in `alidade/__init__.py`.

The still pictures of this page and the logo are drawn too: `dev_tools/make_screenshots.py` and `dev_tools/make_logo_images.py`.

To publish with automatic updates, set `REPOSITORY = "user/repo"` in that same file and upload both files to a GitHub release tagged `vX.Y.Z`:

- `Alidade-Setup-X.Y.Z.exe`, the whole app. It's the one people download the first time.
- `Alidade-Update-X.Y.Z-….exe`, a few MB with only Alidade's own code. The letters at the end are the fingerprint of the libraries it was built with. The app picks it by itself when they match the installed ones; otherwise it downloads the full one. Don't rename it. The very first release goes without it, as nobody has anything to update yet.

Updating a library, or using a new part of Python for the first time, changes the fingerprint: that release is downloaded whole, and the following ones are small again. The app checks the SHA-256 that GitHub provides before installing, and only installs when the button is pressed.

The release notes are what people read: once a day the app checks for a new version and shows a card next to the clock with its number, size, date and the bullet points of those notes (the first five or six), plus *Update now*, *Later* and *Skip this version*. Write them as a short list, one improvement per line.

## License

GPL-3.0. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
