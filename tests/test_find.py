"""Find: matching inside a page. These need no server and no Tesseract."""

from __future__ import annotations

import io

import pymupdf
import pytest

from app import find

TSV_HEAD = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"


def tsv(*rows: str) -> str:
    return TSV_HEAD + "\n".join(rows) + "\n"


def word(line: int, n: int, left: int, top: int, width: int, text: str, conf: float = 90) -> str:
    return f"5\t1\t1\t1\t{line}\t{n}\t{left}\t{top}\t{width}\t20\t{conf}\t{text}"


PAGE = "1\t1\t0\t0\t0\t0\t0\t0\t1000\t2000\t-1\t"


def test_parse_tsv_keeps_real_words_and_the_page_size():
    read = find.parse_tsv(tsv(PAGE, "2\t1\t1\t0\t0\t0\t0\t0\t10\t10\t-1\t", word(1, 1, 100, 200, 80, "Hello"), word(1, 2, 200, 200, 80, "  "), word(1, 3, 300, 200, 80, "ghost", -1)))
    assert read["w"] == 1000 and read["h"] == 2000
    assert [w[5] for w in read["words"]] == ["Hello"]
    assert find.parse_tsv("") is None and find.parse_tsv(tsv("garbage")) is None


def test_word_boxes_cover_just_the_part_of_the_word_that_matched():
    read = find.parse_tsv(tsv(PAGE, word(1, 1, 100, 200, 400, "Compressor")))
    (x0, y0, x1, y1), = find.word_rects(read, "press")
    assert (x0, x1) == pytest.approx((0.1 + 0.4 * 0.3, 0.1 + 0.4 * 0.8), abs=1e-3)  # "press" is chars 3..8 of 10
    assert (y0, y1) == pytest.approx((0.1, 0.11), abs=1e-3)


def test_a_phrase_over_two_words_is_one_box_and_over_two_lines_is_two():
    read = find.parse_tsv(tsv(PAGE, word(1, 1, 100, 200, 100, "check"), word(1, 2, 220, 200, 100, "the"), word(1, 3, 340, 200, 140, "filter"),
                              word(2, 1, 100, 240, 100, "filter"), word(2, 2, 220, 240, 100, "again")))
    same_line = find.word_rects(read, "CHECK the")
    assert len(same_line) == 1 and same_line[0][0] == pytest.approx(0.1) and same_line[0][2] == pytest.approx(0.32)
    wrapped = find.word_rects(read, "the filter filter again")
    assert len(wrapped) == 2 and wrapped[0][1] < wrapped[1][1]
    assert [len(find.word_rects(read, "filter")), find.word_rects(read, "nope"), find.word_rects(read, "  ")] == [2, [], []]


def test_rotated_and_cropped_pages_give_boxes_in_the_page_as_drawn():
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=400)
    page.insert_textbox(pymupdf.Rect(30, 60, 280, 120), "Warranty terms apply to the compressor", fontsize=14)
    flat = find.text_rects(page, "compressor")
    page.set_rotation(90)
    turned = find.text_rects(page, "compressor")
    (a0, b0, a1, b1), = flat
    (c0, d0, c1, d1), = turned
    # turning the page a quarter clockwise sends the top-left corner to the top-right
    assert (c0, c1) == pytest.approx((1 - b1, 1 - b0), abs=2e-3)
    assert (d0, d1) == pytest.approx((a0, a1), abs=2e-3)


def test_one_letter_cannot_make_an_endless_answer(tmp_path):
    doc = pymupdf.open()
    for _ in range(30):
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(36, 36, 560, 800), " ".join(["a"] * 600), fontsize=10)
    path = tmp_path / "many.pdf"
    doc.save(path)
    rows = [{"page": i + 1, "source": "text", "text": " ".join(["a"] * 600)} for i in range(30)]
    found = find.search_document(path, rows, "a")
    assert found["truncated"] is True and find.MAX_MATCHES <= found["total"] < find.MAX_MATCHES + 700


def test_text_printed_twice_on_the_same_spot_is_one_match():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Use the same filter again", fontsize=14)
    page.insert_text((72.6, 100.3), "Use the same filter again", fontsize=14)                 # fake bold: the same words nudged over
    page.insert_text((72, 100), "Use the same filter again", fontsize=14, render_mode=3)      # an invisible OCR layer underneath
    page.insert_text((72, 100), "Use the same filter again", fontsize=14, fontname="cour")    # another font on top
    page.insert_text((72, 160), "The same again, further down the page", fontsize=14)
    assert len(page.search_for("same")) >= 4  # what the PDF library alone reports
    rects = find.text_rects(page, "same")
    assert len(rects) == 2 and rects[0][1] < rects[1][1]  # the overprinted one and the one below it, in order


def test_merging_keeps_separate_matches_apart():
    side_by_side = [[0.1, 0.1, 0.2, 0.12], [0.2, 0.1, 0.3, 0.12], [0.1, 0.3, 0.2, 0.32]]
    assert find.merge_overlaps(side_by_side) == side_by_side
    stacked = [[0.1, 0.1, 0.2, 0.12], [0.5, 0.5, 0.6, 0.52], [0.105, 0.101, 0.21, 0.121]]
    assert find.merge_overlaps(stacked) == [[0.1, 0.1, 0.21, 0.121], [0.5, 0.5, 0.6, 0.52]]
