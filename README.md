<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/mark-dark.png">
    <img src="docs/mark-light.png" alt="Lexicon logo" height="80">
  </picture>
</p>

<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/wordmark-dark.png">
    <img src="docs/wordmark-light.png" alt="Lexicon" height="56">
  </picture>
</h1>

<h3 align="center">Selfhosted Digital Manuals Library.</h3>

<p align="center">
  That drawer full of manuals, but searchable. Helping you RTFM quick.
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/folders-dark.png">
    <img src="docs/screenshots/folders-light.png" alt="Lexicon browsing a library, with the folder tree on the left" width="900">
  </picture>
</p>

<table>
  <tr>
    <td width="50%" align="center">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/search-dark.png">
        <img src="docs/screenshots/search-light.png" alt="Search results with highlighted excerpts">
      </picture>
      <br><sub>Search inside every page, scans included</sub>
    </td>
    <td width="50%" align="center">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/settings-dark.png">
        <img src="docs/screenshots/settings-light.png" alt="The settings page">
      </picture>
      <br><sub>Settings: theme, card size, card details, file type labels, search previews and the document viewer</sub>
    </td>
  </tr>
</table><br>

## Features

- **Your folders, as they are.** Subfolders become folders in the UI. Natural sorting puts "Chapter 2" before "Chapter 10".
- **More than PDFs.** Lexicon reads `.pdf`, `.docx` (Word), `.png`, `.jpg` / `.jpeg` and `.txt`. They're for viewing only: nothing is ever edited, and Download gives you the original file back. Word and text files are searchable straight away; pictures are read with OCR.
- **Search inside every document.** Results are a compact list; press View on one to read a highlighted excerpt and jump to every page in that document that matches. Search also matches file names, ignores accents, and understands word endings (`noodle` finds `noodles`). Put words in "quotes" to match a phrase.
- **OCR for scans.** Pages without a text layer, and pictures of text, are read with Tesseract. Each page is saved as it finishes, so you can search a 400-page scan before it's done.
- **Find in a document.** Open a document and use the Find box in the top bar, like Ctrl+F in a browser but one that works on a phone: every match on the pages is boxed, the box says which one you're on (`3/12`), and Enter or the arrows step through them. It matches what you type, ignoring capitals, inside words and across phrases. It also works on scans and pictures of text: Lexicon reads the page you're looking at to place the boxes. On a computer, Ctrl+F lands in the same box.
- **Next and previous document.** With a document open, swipe left for the next one and right for the previous one (on a computer, press `]` and `[`). It follows the list you opened the document from: the results of a search, the documents in a folder, or a row of cards. The bar says where you are, like `3 of 9`. Swiping is for Lexicon's own reader, ignores a sideways drag while you're zoomed in, and Close or Back still returns to the list.
- **Thumbnails, recently viewed and recently added, sort by name, date, size or page count.** Recently viewed is a row on the index, under the folders, with the documents you opened last. It's kept in your browser, and you can turn it off or clear it in Settings.
- **Settings** (the cog in the sidebar): light, dark or system theme, card size, whether documents show their page count and size, whether each one carries a small file-type label (PDF, DOCX, PNG and so on), whether recently viewed documents are remembered, whether search previews open by themselves, and which viewer to use. They're saved in your browser, so each device keeps its own and Lexicon stores nothing extra.
- **Works on a phone.** The sidebar becomes a drawer, and documents open in Lexicon's own page reader: every page is as wide as the screen, you scroll through them, and a small page box at the bottom jumps to any page. Search words are highlighted on the page, and the Find box sits under the title. (Phone browsers can't be relied on to scroll and zoom a PDF shown inside a page, which is why the reader exists. On a computer, Lexicon uses your browser's own viewer. You can change that in Settings.)
<br>

## Docker Compose

```yaml
services:
  lexicon:
    image: ghcr.io/thornygravy/lexicon:latest
    container_name: lexicon
    ports:
      - 1776:1776
    environment:
      - PUID=1000
      - PGID=1000
    volumes:
      - /appdata/lexicon/config:/config
      - /path/to/manuals:/manuals:ro
    restart: unless-stopped
```

```sh
docker compose up -d
```

Open <http://localhost:1776>. Your first scan starts right away. Documents appear as soon as their text is read, and scanned pages become searchable as OCR finishes them.

The image is built and published automatically by GitHub Actions for `amd64` and `arm64` (Raspberry Pi and other ARM servers). Nothing to compile on your side.

### Updating

```sh
docker compose pull && docker compose up -d
```

**Coming from an older compose file?** It used port `8080` inside the container and a library mounted at `/pdfs`. Lexicon now defaults to `1776` and `/manuals`. Your `/pdfs` mount keeps working as it is, but the port needs one change: make the right side of your port mapping `1776` (for example `8484:1776`), or add `PORT=8080` under `environment` to keep it the way it was.

Your index lives in `/config`, so an update keeps it. Besides `latest`, there are tags for each release (`1.2.3`, `1.2`) and for each commit (`sha-<short hash>`) if you want to pin a version.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/phone-dark.png">
    <img src="docs/screenshots/phone-light.png" alt="Lexicon on a phone: the library, a search with a preview open, and settings" width="760">
  </picture>
</p>

## How it works

- **Your files are never modified.** The library is only read, so you can mount it with `:ro`. OCR text, the search index, thumbnails, the word positions Find uses on scanned pages and the PDF copies described next all live in `/config`.
- **Word files, pictures and text files are turned into a PDF copy for viewing.** Each is converted once and kept in `/config/converted`, then rebuilt automatically if the original changes and removed if the original goes away. Search, OCR, thumbnails and the page reader all work from that copy.
- **`/config` is disposable.** Delete it and Lexicon rebuilds everything from your files. Back it up if you'd rather not wait for OCR again.
- **Scanning is a periodic check, not a file watcher,** so it works on NFS and SMB shares. Press **Rescan** in the sidebar to check immediately.
- **Safe against a missing mount.** If the library folder is empty or unreadable on a scan, Lexicon keeps the existing index instead of wiping it.
- Hidden files and folders (starting with `.`) and system folders like `@eaDir` and `#recycle` are skipped. Symlinked folders are not followed.

## Configuration

Set these as environment variables.

| Variable | Default | What it does |
| --- | --- | --- |
| `PUID`, `PGID` | `1000` | User and group the app runs as. Files in `/config` are owned by them. |
| `LEXICON_SCAN_INTERVAL` | `300` | Seconds between checks for new, changed or removed files. `0` means only at startup and when you press Rescan. |
| `LEXICON_OCR` | `true` | Turn OCR on or off. |
| `LEXICON_OCR_LANGS` | `eng` | Tesseract languages, joined with `+`, e.g. `eng+deu`. They must be installed in the image (see below). |
| `LEXICON_OCR_WORKERS` | `2` | Documents OCR'd in parallel. Each uses about one CPU core. |
| `LEXICON_OCR_DPI` | `300` | Resolution pages are rendered at for OCR. `200` is faster and usually fine for clean scans. |
| `LEXICON_OCR_MIN_CHARS` | `25` | A PDF page with less text than this is treated as a scan and sent to OCR. (Pictures are always read. Word files only have empty pages read, and text files are never read with OCR.) |
| `LEXICON_USER`, `LEXICON_PASSWORD` | unset | Set both to require a login (HTTP basic auth). |
| `LEXICON_LOG_LEVEL` | `INFO` | `DEBUG` for more detail. |
| `PORT` | `1776` | Port inside the container. |

### OCR languages

The published image includes English, German, French, Spanish, Italian, Portuguese, Dutch, Polish and Russian (`eng deu fra spa ita por nld pol rus`). OCR uses English unless you say otherwise. To read other languages, list them in the compose file and restart:

```yaml
    environment:
      LEXICON_OCR_LANGS: eng+deu
```

Each extra language makes OCR a little slower, so list only the ones your documents need. Lexicon logs a warning at startup for any requested language that isn't installed. For a language that isn't in the list, see [Build it yourself](#build-it-yourself).

## Security

There is no user system yet. If Lexicon is reachable from outside your home network, put it behind a reverse proxy with authentication (Authelia, Authentik, Caddy basic auth, and so on), or set `LEXICON_USER` and `LEXICON_PASSWORD` and serve it over HTTPS. Basic auth sends the password with every request, so don't use it over plain HTTP outside your LAN.

## Build it yourself

Clone or download this repository, then in `docker-compose.yml` replace the `image:` line with:

```yaml
    build:
      context: .
      args:
        TESSERACT_LANGS: "eng jpn"     # any Tesseract language codes, separated by spaces
```

Start it with `docker compose up -d --build`, and set `LEXICON_OCR_LANGS` to match (for example `eng+jpn`). Leave out `args` to get the same languages as the published image. After pulling new code, run the same command again to rebuild.

## Develop

```sh
pip install -r requirements.txt pytest httpx      # plus tesseract-ocr on your PATH
python scripts/make_demo_library.py /tmp/demo/pdfs
LEXICON_LIBRARY=/tmp/demo/pdfs LEXICON_CONFIG=/tmp/demo/config PORT=8484 python -m app
pytest -q
```

The API is documented at `/docs` while the app is running.

## Known limits

- **Word files are re-flowed, not reproduced.** Lexicon lays the text out again on small pages meant for reading: headings, bold and italic, lists, tables and pictures come through, but headers and footers, text boxes, comments, tracked changes and the exact page layout don't. Password-protected files and the old `.doc` format can't be read. Download gives you the original. Word files over 64 MB and text files over 8 MB are skipped.
- **Not supported yet:** OpenDocument (`.odt`), WordPad's `.rtf`, `.doc`, other image types (`.gif`, `.webp`, `.tiff`) and everything else that isn't listed above. They're ignored, not changed.
- On a computer, opening a PDF uses your browser's built-in viewer. Page jumps work everywhere; highlighting the search term inside that viewer depends on the browser. Lexicon's own reader always highlights.
- The Find box belongs to Lexicon's own reader. In your browser's built-in viewer on a computer, use that viewer's own Ctrl+F, or switch the viewer to Lexicon's reader in Settings.
- On a scanned page, Find's count comes from the OCR text, and the boxes appear a moment after you reach the page (Tesseract reads it once, then it's remembered). If OCR misread a word, Find can't find it.
- A single document is OCR'd by one worker. Several large scanned books run in parallel, but one huge book does not split across workers.
- Search is word-based with English stemming. It won't find a word that OCR misread.
- Encrypted PDFs are listed but can't be indexed.

## License

Lexicon is free software under the [GNU Affero General Public License v3.0](LICENSE). You can use, change and share it, and sell it too, as long as anyone you give it to, or anyone who uses your modified version over a network, can get the source under the same license. If you only run it for yourself, nothing changes for you.

It builds on [PyMuPDF](https://pymupdf.readthedocs.io/), which is also AGPL-3.0, reads Word files with [mammoth](https://github.com/mwilliamson/python-mammoth) (BSD 2-Clause), and uses [Tesseract](https://github.com/tesseract-ocr/tesseract) (Apache 2.0) for OCR.

## Ideas for later

More formats (OpenDocument, RTF, more image types), a sorted, category-style view on top of your folders, multiple libraries, per-user accounts, OPDS, a REST token for scripts, and a file watcher for local disks.
