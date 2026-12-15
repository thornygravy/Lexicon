#!/usr/bin/env python3
"""Rebuild every logo-derived image from the two originals in docs/brand/.

    pip install pillow
    python scripts/make_brand_assets.py

Originals (light artwork on a transparent background; they are recoloured below):
    docs/brand/lexicon-logo.png   the mark on its own (the book with the cog)
    docs/brand/logo-title.png     the mark with the LEXICON wordmark under it

Writes:
    docs/mark-dark.png            README header, the book and cog on its own, for dark themes (white)
    docs/mark-light.png           the same for light themes (dark ink)
    docs/wordmark-dark.png        README header, the LEXICON lettering, for dark themes (white)
    docs/wordmark-light.png       the same for light themes (dark ink)
    docs/logo-dark.png            the whole lockup in one picture, for places that want a single image (white)
    docs/logo-light.png           the same in dark ink
    docs/icon-512.png             app icon for dashboards and container templates
    docs/social-preview.png       1280x640 card, laid out like the README header: mark, wordmark, tagline.
                                  Upload it in the repo's Settings > Social preview
    app/static/logo-mark.png      the mark, used as a CSS mask so it follows the page's text color
    app/static/logo-word.png      the LEXICON wordmark cut out of the lockup, used the same way in the page header
    app/static/favicon-dark.png   browser tab icon for dark tabs (white mark, transparent background)
    app/static/favicon-light.png  browser tab icon for light tabs (navy mark, transparent background)
    app/static/apple-touch-icon.png   home screen icon on iPhone and iPad
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent


def trim(im: Image.Image) -> Image.Image:
    """Crop away empty margins, so every size is worked out from the artwork itself."""
    box = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    return im.crop(box) if box else im


def wordmark_of(lockup: Image.Image) -> Image.Image:
    """The lettering under the mark: everything below the widest empty band of rows in the lockup."""
    inked = (np.array(lockup.getchannel("A")) > 20).any(axis=1)
    best, start = (0, 0), None
    for y, row in enumerate(inked):
        if not row and start is None:
            start = y
        elif row and start is not None:
            best = max(best, (y - start, y), key=lambda b: b[0])
            start = None
    return trim(lockup.crop((0, best[1], lockup.width, lockup.height)))


MARK = trim(Image.open(ROOT / "docs/brand/lexicon-logo.png").convert("RGBA"))
TITLE = trim(Image.open(ROOT / "docs/brand/logo-title.png").convert("RGBA"))
WORD = wordmark_of(TITLE)

TILE_BG = (14, 19, 32)      # --bg in app/static/style.css (#0e1320)
INK_LIGHT = (21, 27, 46)    # --text in the light theme (#151b2e)
WHITE = (255, 255, 255)


def tint(im: Image.Image, rgb) -> Image.Image:
    """Same shape and transparency, one flat color."""
    out = Image.new("RGBA", im.size, rgb + (0,))
    out.putalpha(im.getchannel("A"))
    return out


def fit(im: Image.Image, *, width=None, height=None) -> Image.Image:
    if width is not None:
        height = round(im.height * width / im.width)
    else:
        width = round(im.width * height / im.height)
    return im.resize((width, height), Image.LANCZOS)


def save(im: Image.Image, path: str) -> None:
    out = ROOT / path
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, optimize=True)
    print(f"{path:34} {im.width}x{im.height}  {out.stat().st_size / 1024:.0f} KB")


def bare_icon(size: int, rgb, fill: float = 0.94) -> Image.Image:
    """The mark alone on a transparent square. Fills most of the height so it stays readable at 16px."""
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mark = fit(tint(MARK, rgb), height=round(size * fill))
    canvas.alpha_composite(mark, ((size - mark.width) // 2, (size - mark.height) // 2))
    return canvas


def tile(size: int, fill: float, rounded: bool) -> Image.Image:
    """Dark square with the white mark centered. `fill` is the mark's height as a share of the tile."""
    s = 4                                   # draw large, then shrink, for smooth corners
    big = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    if rounded:
        d.rounded_rectangle((0, 0, size * s - 1, size * s - 1), radius=int(size * s * 0.22), fill=TILE_BG + (255,))
    else:
        d.rectangle((0, 0, size * s, size * s), fill=TILE_BG + (255,))
    mark = fit(tint(MARK, WHITE), height=round(size * s * fill))
    big.alpha_composite(mark, ((big.width - mark.width) // 2, (big.height - mark.height) // 2))
    return big.resize((size, size), Image.LANCZOS)


# README header, one per theme (the README picks with prefers-color-scheme). It is built like btrfs-ui's:
# the mark and the wordmark are two pictures, shown at height 100 and height 56. The wordmark picture has
# the same breathing room around its lettering as btrfs-ui's (the lettering is 63% of the picture's height),
# so the two READMEs look alike at the same sizes.
WORD_SHARE = 131 / 209


def readme_wordmark(rgb, lettering_height: int = 131) -> Image.Image:
    word = fit(tint(WORD, rgb), height=lettering_height)
    height = round(lettering_height / WORD_SHARE)
    side = round(lettering_height * 0.1)
    canvas = Image.new("RGBA", (word.width + 2 * side, height), (0, 0, 0, 0))
    canvas.alpha_composite(word, (side, (height - word.height) // 2))
    return canvas


save(fit(tint(MARK, WHITE), height=256), "docs/mark-dark.png")
save(fit(tint(MARK, INK_LIGHT), height=256), "docs/mark-light.png")
save(readme_wordmark(WHITE), "docs/wordmark-dark.png")
save(readme_wordmark(INK_LIGHT), "docs/wordmark-light.png")
save(fit(tint(TITLE, WHITE), width=1000), "docs/logo-dark.png")
save(fit(tint(TITLE, INK_LIGHT), width=1000), "docs/logo-light.png")

# Icons
save(tile(512, 0.60, rounded=True), "docs/icon-512.png")
save(bare_icon(64, WHITE), "app/static/favicon-dark.png")
save(bare_icon(64, INK_LIGHT), "app/static/favicon-light.png")
save(tile(180, 0.60, rounded=False).convert("RGB"), "app/static/apple-touch-icon.png")  # iOS rounds the corners itself

# The mark and the wordmark, for the web UI's header
save(fit(tint(MARK, WHITE), height=256), "app/static/logo-mark.png")
save(fit(tint(WORD, WHITE), height=72), "app/static/logo-word.png")

# Social preview: 1280x640 is what GitHub recommends. Same arrangement as the README header (mark over wordmark),
# at the same proportions: mark 100 : wordmark picture 56, so the lettering is about 35% of the mark's height.
TAGLINE = "Browse your documents. Search inside every page."
TAGLINE_RGB = (139, 149, 176)   # --muted in the dark theme
FONTS = [
    "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
    "/usr/share/fonts/truetype/inter/Inter-Regular.ttf",
    "/Library/Fonts/Inter-Regular.otf",
    "C:/Windows/Fonts/segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def tagline_font(size: int):
    for path in FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return None


card = Image.new("RGBA", (1280, 640), TILE_BG + (255,))
mark = fit(tint(MARK, WHITE), height=250)
word = fit(tint(WORD, WHITE), height=round(250 * 0.35))
font = tagline_font(30)
gap_mark_word, gap_word_tagline = 52, 54
tag_h = 30 if font else 0
total = mark.height + gap_mark_word + word.height + (gap_word_tagline + tag_h if font else 0)
y = (card.height - total) // 2
card.alpha_composite(mark, ((card.width - mark.width) // 2, y))
y += mark.height + gap_mark_word
card.alpha_composite(word, ((card.width - word.width) // 2, y))
if font:
    y += word.height + gap_word_tagline
    d = ImageDraw.Draw(card)
    d.text((card.width / 2, y), TAGLINE, font=font, fill=TAGLINE_RGB + (255,), anchor="mt")
else:
    print("note: no Inter or similar font found, social preview made without the tagline")
save(card.convert("RGB"), "docs/social-preview.png")
