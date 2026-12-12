"""Builds a small demo library: a typical messy home folder (manuals, notes, a scan), with generic made-up titles.

Usage:  python scripts/make_demo_library.py /tmp/demo/pdfs
Then:   LEXICON_LIBRARY=/tmp/demo/pdfs LEXICON_CONFIG=/tmp/demo/config PORT=8484 python -m app

It looks like a real home folder: a garage, the house, a network closet, a car audio project, a home theater, plus
recipes, taxes, a scanned page that needs OCR to be searchable, and a few files that aren't PDFs (a Word document,
a text note and a photo of a receipt).
"""
import pathlib
import random
import sys
import zipfile

import pymupdf

root = pathlib.Path(sys.argv[1])
random.seed(7)

BODY = ("The committee reviewed the quarterly figures and agreed that the timeline for the next phase should be "
        "extended by two weeks. Several members noted that the supplier contract includes a clause covering delays, "
        "and that the warranty terms remain unchanged. A follow-up meeting will confirm the final schedule. ")

# One colour family per kind of document, so the covers read as groups on a shelf.
AUTO = (0.70, 0.27, 0.18)
HOME = (0.14, 0.45, 0.50)
NET = (0.22, 0.30, 0.62)
STEREO = (0.45, 0.25, 0.55)
THEATER = (0.12, 0.17, 0.30)
OTHER = (0.45, 0.35, 0.20)


def tint(rgb):
    return tuple(max(0.05, min(0.9, c + random.uniform(-0.06, 0.06))) for c in rgb)


def make(path, title, pages, accent, band=True):
    path = root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for i, text in enumerate(pages):
        p = doc.new_page()
        if i == 0:
            if band:
                p.draw_rect(pymupdf.Rect(0, 0, 595, 150), color=None, fill=tint(accent))
            p.insert_textbox(pymupdf.Rect(48, 48, 547, 140), title, fontsize=30, fontname="tiro", color=(1, 1, 1) if band else (0, 0, 0))
            p.insert_textbox(pymupdf.Rect(48, 180, 547, 800), text, fontsize=12, fontname="helv", lineheight=1.45)
        else:
            p.insert_textbox(pymupdf.Rect(48, 60, 547, 800), text, fontsize=12, fontname="helv", lineheight=1.45)
    doc.save(path)


def para(*extra):
    return (BODY * 2) + " ".join(extra) + " " + (BODY * 2)


def manual(path, title, accent, pages, *notes):
    make(path, title, [para(n) for n in notes] + [para()] * (pages - len(notes)), accent)


# --- the garage
manual("Garage/Truck Owner Manual.pdf", "Truck Owner Manual", AUTO, 8, "Check the tire pressure monthly. The warranty covers the drivetrain for five years.")
manual("Garage/Brake Pad Replacement.pdf", "Brake Pad Replacement", AUTO, 3, "Support the caliper so it does not hang from the brake hose.")
manual("Garage/Engine Rebuild Notes.pdf", "Engine Rebuild Notes", AUTO, 5, "Torque the head bolts in the order shown, in three passes.")
manual("Garage/OBD Fault Code Reference.pdf", "OBD Fault Code Reference", AUTO, 4, "P0301 means a misfire was detected in cylinder one.")
manual("Garage/Tire Rotation Schedule.pdf", "Tire Rotation Schedule", AUTO, 2, "Rotate every 6,000 miles. Front-wheel-drive vehicles move the fronts straight back.")
manual("Garage/Vehicle Service Log.pdf", "Vehicle Service Log", AUTO, 2, "Oil change, 4,800 miles. Warranty service due next spring.")

# --- the house
manual("Home/Dishwasher Installation Guide.pdf", "Dishwasher Installation Guide", HOME, 6, "Connect the drain hose before the water supply. The warranty is void if the unit is installed without a licensed plumber.")
manual("Home/Refrigerator User Guide.pdf", "Refrigerator User Guide", HOME, 7, "Set the fresh food compartment to 37 degrees. The water filter lasts six months.")
manual("Home/Washer and Dryer Manual.pdf", "Washer and Dryer Manual", HOME, 9, "Clean the lint trap after every load. Warranty registration is on the back cover.")
manual("Home/Oven Quick Start.pdf", "Oven Quick Start", HOME, 2, "Preheat takes about twelve minutes. Convection mode lowers the temperature by 25 degrees.")
manual("Home/Microwave Manual.pdf", "Microwave Manual", HOME, 3, "Never run the microwave empty. Use microwave-safe dishes only.")

# --- the network closet
manual("Network/Router Setup Guide.pdf", "Router Setup Guide", NET, 4, "Connect the modem to the WAN port and open the admin page at 192.168.1.1.", "Change the default password and enable WPA3.")
manual("Network/Managed Switch Configuration.pdf", "Managed Switch Configuration", NET, 6, "Create VLAN 20 for the cameras and tag it on the uplink port.")
manual("Network/WiFi Access Point Survey.pdf", "WiFi Access Point Survey", NET, 3, "Place the access point on the ceiling, away from metal ducts.")
manual("Network/Firewall Rules Cheatsheet.pdf", "Firewall Rules Cheatsheet", NET, 2, "Deny inbound by default. Allow established and related connections first.")
manual("Network/Ethernet Cabling Reference.pdf", "Ethernet Cabling Reference", NET, 3, "Cat6 is fine up to 55 metres at 10 gigabit; use Cat6a beyond that.")

# --- the car audio project
manual("Car Audio/Head Unit Install Guide.pdf", "Head Unit Install Guide", STEREO, 5, "Match the harness colours before cutting anything. Keep the factory plug for resale.")
manual("Car Audio/Amplifier Wiring Diagram.pdf", "Amplifier Wiring Diagram", STEREO, 2, "Fuse the power wire within 18 inches of the battery.")
manual("Car Audio/Subwoofer Enclosure Design.pdf", "Subwoofer Enclosure Design", STEREO, 4, "A sealed box gives tighter bass. Allow 1.25 cubic feet for a 12 inch driver.")
manual("Car Audio/Car Audio Fundamentals.pdf", "Car Audio Fundamentals", STEREO, 6, "Start with sound deadening on the doors before upgrading speakers.")

# --- the living room
manual("Home Theater/AV Receiver Manual.pdf", "AV Receiver Manual", THEATER, 10, "Run the room calibration with the microphone at ear height in the main seat.")
manual("Home Theater/Soundbar Setup.pdf", "Soundbar Setup", THEATER, 2, "Use the HDMI ARC port on the TV. Disable the TV's own speakers.")
manual("Home Theater/Projector Mounting Guide.pdf", "Projector Mounting Guide", THEATER, 4, "Throw distance for a 100 inch screen is about 3.2 metres.")
manual("Home Theater/HDMI Cable Guide.pdf", "HDMI Cable Guide", THEATER, 2, "Ultra high speed cables are needed for 4K at 120 hertz.")
manual("Home Theater/Surround Speaker Placement.pdf", "Surround Speaker Placement", THEATER, 3, "Place the surround speakers slightly behind the listening position.")

# --- everything else
make("Recipes/Lasagna.pdf", "Classic Lasagna", [para("Layer the noodles with béchamel and ragù."), para("Spread the ricotta between the layers, then finish with mozzarella.")], (0.72, 0.25, 0.2))
make("Recipes/Sourdough Starter.pdf", "Sourdough Starter Guide", [para("Feed the starter daily with equal parts flour and water."), para("A mature starter doubles within six hours and smells pleasantly sour.")], (0.55, 0.4, 0.15))
make("Taxes/2024/Invoice Acme.pdf", "Invoice 2024-031", [para("Invoice from Acme Corporation for consulting services rendered in January.")], (0.25, 0.25, 0.28))
make("Taxes/2024/Receipts.pdf", "Receipts, Q1", [para("Office supplies, shipping and software subscriptions.")] * 2, (0.5, 0.3, 0.3))
for n in (1, 2, 3):
    make(f"Books/Field Notes/Chapter {n}.pdf", f"Chapter {n}", [para(f"Notes for chapter {n}. Weather lore from the old almanac is collected here.")] * 2, OTHER, band=False)

# a scanned page: only a picture of text, no text layer, so it needs OCR to be searchable
src = pymupdf.open()
sp = src.new_page()
sp.insert_textbox(pymupdf.Rect(60, 90, 540, 700), "Quarterly widget shipment manifest\n\nPallets received: 14\nDamaged in transit: 2\nSigned: R. Alvarez", fontsize=26, fontname="cour")
pix = sp.get_pixmap(dpi=200)
(root / "Scans").mkdir(parents=True, exist_ok=True)
d = pymupdf.open()
np_ = d.new_page()
np_.insert_image(np_.rect, pixmap=pix)
d.save(root / "Scans" / "Shipment Manifest.pdf")

# --- files that aren't PDFs: Word documents, text notes and pictures are read too
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def word_file(path, heading, lines, table):
    """A small .docx written by hand, so this script needs nothing beyond PyMuPDF."""
    body = f'<w:p><w:r><w:rPr><w:b/><w:sz w:val="36"/></w:rPr><w:t>{heading}</w:t></w:r></w:p>'
    body += "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in lines)
    rows = "".join("<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in row) + "</w:tr>" for row in table)
    parts = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/document.xml": f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{W}"><w:body>{body}<w:tbl><w:tblPr><w:tblBorders><w:top w:val="single" w:sz="4"/><w:left w:val="single" w:sz="4"/><w:bottom w:val="single" w:sz="4"/><w:right w:val="single" w:sz="4"/><w:insideH w:val="single" w:sz="4"/><w:insideV w:val="single" w:sz="4"/></w:tblBorders></w:tblPr>{rows}</w:tbl></w:body></w:document>',
    }
    path = root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)


word_file(
    "Home/Warranty Registration.docx",
    "Appliance warranty registration",
    ["Keep this page with the receipts. The extended warranty covers the compressor for five years and the control board for two.",
     "Call the service line before any repair, or the warranty may not apply."],
    [["Appliance", "Warranty ends"], ["Refrigerator", "March 2029"], ["Dishwasher", "June 2026"], ["Dryer", "November 2027"]],
)
(root / "Home").mkdir(parents=True, exist_ok=True)
(root / "Home" / "Appliance Notes.txt").write_text(
    "Appliance notes\n\n- Dishwasher: run the rinse aid refill every month.\n- Fridge: replace the water filter in April and October.\n"
    "- Dryer: the warranty card is in the kitchen drawer.\n", encoding="utf-8")

# a photo of a receipt: pixels only, so it is searchable through OCR like the scanned PDF
shot = pymupdf.open()
rp = shot.new_page(width=420, height=300)
rp.insert_textbox(pymupdf.Rect(24, 26, 396, 280), "HARDWARE DEPOT\nCopper fittings   $18.40\nSolder and flux   $9.15\nTotal   $27.55", fontsize=22, fontname="cour")
(root / "Taxes" / "2024").mkdir(parents=True, exist_ok=True)
rp.get_pixmap(dpi=150).save(root / "Taxes" / "2024" / "Hardware Receipt.png")
