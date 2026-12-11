<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.png">
    <img src="docs/logo-light.png" alt="Lexicon" height="180">
  </picture>
</p>
<br>

<p align="center">
  A self-hosted library for your PDFs. Point it at the folders you already have and get a fast web UI to browse them and search inside every one, including scanned pages.<br>
  Think Jellyfin, but for PDFs: your folders stay exactly as they are, and Lexicon builds a searchable library on top.
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/categories-dark.png">
    <img src="docs/screenshots/categories-light.png" alt="Lexicon's Categories view: shelves of PDFs grouped by topic" width="900">
  </picture>
</p>

<table>
  <tr>
    <td width="50%" align="center">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/folders-dark.png">
        <img src="docs/screenshots/folders-light.png" alt="The Folders view, which mirrors the folders on disk">
      </picture>
      <br><sub>Folders: your PDFs exactly as you arranged them</sub>
    </td>
    <td width="50%" align="center">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/search-dark.png">
        <img src="docs/screenshots/search-light.png" alt="Search results with highlighted excerpts">
      </picture>
      <br><sub>Search inside every page, scans included</sub>
    </td>
  </tr>
</table>

## Quick start

```yaml
services:
  lexicon:
    image: ghcr.io/thornygravy/lexicon:latest
    container_name: lexicon
    ports:
      - 8484:8080
    environment:
      - PUID=1000
      - PGID=1000
    volumes:
      - /appdata/lexicon/config:/config
      - /path/to/pdfs:/pdfs:ro
    restart: unless-stopped
```

```sh
docker compose up -d
```

Open <http://localhost:8484>. Your first scan starts right away. PDFs appear as soon as their text is read, and scanned pages become searchable as OCR finishes them.

The image is built and published automatically by GitHub Actions for `amd64` and `arm64` (Raspberry Pi and other ARM servers). Nothing to compile on your side.

### Updating

```sh
docker compose pull && docker compose up -d
```

Your index, settings and categories live in `/config`, so an update keeps them. Besides `latest`, there are tags for each release (`1.2.3`, `1.2`) and for each commit (`sha-<short hash>`) if you want to pin a version.

## What you get

- **Your folders, as they are.** Subfolders become folders in the UI. Natural sorting puts "Chapter 2" before "Chapter 10".
- **Search inside every PDF.** Results are a compact list of PDFs; press See on one to read a highlighted excerpt and jump to every page in that document that matches. Search also matches file names, ignores accents, and understands word endings (`noodle` finds `noodles`). Put words in "quotes" to match a phrase.
- **OCR for scans.** Pages without a text layer are read with Tesseract. Each page is saved as it finishes, so you can search a 400-page scan before it's done.
- **Two ways to browse, one switch.** Folders shows your PDFs as they are on disk. Categories groups them by topic, like shelves in a media app. The switch is at the top of the sidebar, and you pick which one opens first in Settings.
- **Categories you define.** Make *Automotive*, *Appliances*, *Networking*, *Car Stereo*, *Home Theater*, whatever fits your collection. A PDF joins a category when its file or folder name contains the category's name or one of its keywords. Open any PDF and use its **Categories** button to add it to one by hand, or keep it out of one it matched by mistake. A PDF can be in several categories, and nothing is ever hidden: PDFs that match none appear under *Uncategorized*.
- **Thumbnails, recently added, sort by name, date, size or page count.**
- **Settings** (the cog at the bottom of the sidebar): default view, light, dark or system theme, whether search previews open by themselves, and the category editor.
- **Works on a phone.** The sidebar becomes a drawer.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/phone-dark.png">
    <img src="docs/screenshots/phone-light.png" alt="Lexicon on a phone: categories, the drawer, and a search" width="760">
  </picture>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/settings-dark.png">
    <img src="docs/screenshots/settings-light.png" alt="The settings page with the category editor" width="760">
  </picture>
</p>

### Categories in practice

- **Start with the examples.** In an empty Categories view, press *Add example categories*, then edit the keywords to fit your own file names. Keywords are matched as whole words (`brake` finds `Brake Pads.pdf` and `Brakes`, but not `Brakeman`) and ignore capitals.
- **Look inside the PDFs, if you want.** Each category has an *Also look inside the PDFs* option that matches keywords against the text of every page, scans included. It's handy when file names say little, but it can pull in extras: a common word like "contract" will match a lot. Take any stray PDF out by hand.
- **Hand-picked choices stick.** They're remembered by file path, so they survive a rescan or a rebuilt index. Rename or move the file and Lexicon treats it as a new PDF.

## How it works

- **Your PDFs are never modified.** The library is only read, so you can mount it with `:ro`. OCR text, the search index and thumbnails live in `/config`.
- **`/config` holds two kinds of data.** The search index, OCR text and thumbnails (`lexicon.db` and `thumbs/`) are disposable: delete them and Lexicon rebuilds everything from your PDFs. Your settings and categories are in `library.json`, which can't be rebuilt, so include `/config` in your backups. It's a small, plain JSON file.
- **Scanning is a periodic check, not a file watcher,** so it works on NFS and SMB shares. Press **Rescan** in the sidebar to check immediately.
- **Safe against a missing mount.** If the library folder is empty or unreadable on a scan, Lexicon keeps the existing index instead of wiping it.
- Hidden files and folders (starting with `.`) and system folders like `@eaDir` and `#recycle` are skipped. Symlinked folders are not followed.

## Configuration

Set these as environment variables.

| Variable | Default | What it does |
| --- | --- | --- |
| `PUID`, `PGID` | `1000` | User and group the app runs as. Files in `/config` are owned by them. |
| `LEXICON_SCAN_INTERVAL` | `300` | Seconds between checks for new, changed or removed PDFs. `0` means only at startup and when you press Rescan. |
| `LEXICON_OCR` | `true` | Turn OCR on or off. |
| `LEXICON_OCR_LANGS` | `eng` | Tesseract languages, joined with `+`, e.g. `eng+deu`. They must be installed in the image (see below). |
| `LEXICON_OCR_WORKERS` | `2` | PDFs OCR'd in parallel. Each uses about one CPU core. |
| `LEXICON_OCR_DPI` | `300` | Resolution pages are rendered at for OCR. `200` is faster and usually fine for clean scans. |
| `LEXICON_OCR_MIN_CHARS` | `25` | A page with less text than this is treated as a scan and sent to OCR. |
| `LEXICON_USER`, `LEXICON_PASSWORD` | unset | Set both to require a login (HTTP basic auth). |
| `LEXICON_LOG_LEVEL` | `INFO` | `DEBUG` for more detail. |
| `PORT` | `8080` | Port inside the container. |

### OCR languages

The published image includes English, German, French, Spanish, Italian, Portuguese, Dutch, Polish and Russian (`eng deu fra spa ita por nld pol rus`). OCR uses English unless you say otherwise. To read other languages, list them in the compose file and restart:

```yaml
    environment:
      LEXICON_OCR_LANGS: eng+deu
```

Each extra language makes OCR a little slower, so list only the ones your PDFs need. Lexicon logs a warning at startup for any requested language that isn't installed. For a language that isn't in the list, see [Build it yourself](#build-it-yourself).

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

- Opening a PDF uses your browser's built-in viewer. Page jumps work everywhere; highlighting the search term inside the viewer depends on the browser. Phones usually open the file in their own viewer.
- A single PDF is OCR'd by one worker. Several large scanned books run in parallel, but one huge book does not split across workers.
- Search is word-based with English stemming. It won't find a word that OCR misread.
- Encrypted PDFs are listed but can't be indexed.

## License

Lexicon is free software under the [GNU Affero General Public License v3.0](LICENSE). You can use, change and share it, and sell it too, as long as anyone you give it to, or anyone who uses your modified version over a network, can get the source under the same license. If you only run it for yourself, nothing changes for you.

It builds on [PyMuPDF](https://pymupdf.readthedocs.io/), which is also AGPL-3.0, and uses [Tesseract](https://github.com/tesseract-ocr/tesseract) (Apache 2.0) for OCR.

## Ideas for later

Putting categories in your own order, suggesting categories from what's inside a PDF, multiple libraries, per-user accounts, a bundled PDF reader with in-page highlights, OPDS, a REST token for scripts, and a file watcher for local disks.
