"""Tests run on scans generated here, so no sample documents are needed."""

import io
import sys

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
import pytest
from PIL import Image, ImageDraw

from lossy_pdf import PDFCompressor, default_output_path, parse_size
from lossy_pdf.compressor import main

A4 = (595, 842)

# A one-page PDF holding real text, as a word processor would produce
TEXT_PDF = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj
4 0 obj<</Length 44>>stream
BT /F1 24 Tf 72 700 Td (Hello lossy-pdf) Tj ET
endstream endobj
5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
trailer<</Root 1 0 R>>
%%EOF
"""


def scan_image(width, height):
    """A noisy page with dark lines on it, which compresses like a photographed document."""
    noise = Image.effect_noise((width, height), 18).convert("RGB")
    image = Image.blend(noise, Image.new("RGB", (width, height), (235, 230, 220)), 0.75)
    draw = ImageDraw.Draw(image)
    for line in range(40):
        y = int(height * 0.06) + line * int(height * 0.022)
        draw.rectangle([width * 0.1, y, width * 0.85, y + height * 0.005], fill=(40, 40, 50))
    return image


def make_scan(path, pages):
    """pages: list of (page size in points, image size in pixels)."""
    pdf = pdfium.PdfDocument.new()
    for (width, height), (px_width, px_height) in pages:
        jpeg = io.BytesIO()
        scan_image(px_width, px_height).save(jpeg, "JPEG", quality=95)
        page = pdf.new_page(width, height)
        picture = pdfium.PdfImage.new(pdf)
        picture.load_jpeg(jpeg, inline=True)
        picture.set_matrix(pdfium.PdfMatrix().scale(width, height))
        page.insert_obj(picture)
        page.gen_content()
    pdf.save(str(path))
    pdf.close()
    return str(path)


def describe(path):
    """Page sizes in points and the pixel size of each page's image."""
    pdf = pdfium.PdfDocument(str(path))
    sizes, pixels = [], []
    for page in pdf:
        sizes.append(tuple(round(value) for value in page.get_size()))
        images = list(page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_IMAGE]))
        pixels.append(tuple(images[0].get_px_size()) if images else None)
    pdf.close()
    return sizes, pixels


@pytest.fixture
def scan(tmp_path):
    return make_scan(tmp_path / "scan.pdf", [(A4, (2480, 3508))] * 2)


@pytest.mark.parametrize("level,long_edge", [("low", 2400), ("medium", 1750), ("high", 1250)])
def test_levels_shrink_and_keep_page_size(scan, tmp_path, level, long_edge):
    out = tmp_path / "out.pdf"
    compressor = PDFCompressor()

    assert compressor.compress_pdf(scan, str(out), compression_level=level)

    sizes, pixels = describe(out)
    assert sizes == [A4, A4]
    assert max(pixels[0]) == long_edge
    assert out.stat().st_size < compressor.compression_stats["original_size"]
    assert compressor.compression_stats["compression_ratio"] > 50


def test_higher_levels_give_smaller_files(scan, tmp_path):
    sizes = []
    for level in ("low", "medium", "high"):
        out = tmp_path / f"{level}.pdf"
        PDFCompressor().compress_pdf(scan, str(out), compression_level=level)
        sizes.append(out.stat().st_size)
    assert sizes[0] > sizes[1] > sizes[2]


def test_resolution_does_not_depend_on_page_size_in_points(tmp_path):
    # Phone scans often declare one point per pixel, giving a huge page
    scan = make_scan(tmp_path / "big.pdf", [((1694, 2362), (1694, 2362))])
    out = tmp_path / "out.pdf"

    assert PDFCompressor().compress_pdf(scan, str(out), compression_level="medium")

    sizes, pixels = describe(out)
    assert sizes == [(1694, 2362)]
    assert max(pixels[0]) == 1750


def test_low_resolution_scan_is_not_upsampled(tmp_path):
    scan = make_scan(tmp_path / "small.pdf", [(A4, (800, 1132))])
    out = tmp_path / "out.pdf"

    assert PDFCompressor().compress_pdf(scan, str(out), compression_level="low")

    _, pixels = describe(out)
    assert max(pixels[0]) <= 1134


def test_max_size_fits_at_the_best_quality_that_fits(scan, tmp_path):
    roomy, tight = tmp_path / "roomy.pdf", tmp_path / "tight.pdf"

    assert PDFCompressor().compress_pdf(scan, str(roomy), max_size=parse_size("400KB"))
    assert PDFCompressor().compress_pdf(scan, str(tight), max_size=parse_size("150KB"))

    assert roomy.stat().st_size <= 400_000
    assert tight.stat().st_size <= 150_000
    assert roomy.stat().st_size > tight.stat().st_size
    assert not list(tmp_path.glob("*.tmp"))


def test_max_size_out_of_reach_still_writes_the_smallest(scan, tmp_path):
    out = tmp_path / "out.pdf"

    assert PDFCompressor().compress_pdf(scan, str(out), max_size=10_000) is False

    assert out.exists()
    assert out.stat().st_size > 10_000
    assert not list(tmp_path.glob("*.tmp"))


def test_max_size_already_met_copies_the_input(tmp_path):
    scan = make_scan(tmp_path / "small.pdf", [(A4, (800, 1132))])
    out = tmp_path / "out.pdf"

    assert PDFCompressor().compress_pdf(scan, str(out), max_size=parse_size("5MB"))

    assert out.read_bytes() == (tmp_path / "small.pdf").read_bytes()


def test_text_pdf_is_copied_rather_than_enlarged(tmp_path):
    source = tmp_path / "text.pdf"
    source.write_bytes(TEXT_PDF)
    out = tmp_path / "out.pdf"

    assert PDFCompressor().compress_pdf(str(source), str(out))

    assert out.read_bytes() == TEXT_PDF


def test_refuses_to_overwrite_the_input(scan, tmp_path):
    before = (tmp_path / "scan.pdf").read_bytes()

    assert PDFCompressor().compress_pdf(scan, scan) is False
    assert PDFCompressor().compress_pdf(scan, scan, max_size=1000) is False

    assert (tmp_path / "scan.pdf").read_bytes() == before


def test_missing_and_unreadable_files_fail_cleanly(tmp_path):
    junk = tmp_path / "junk.pdf"
    junk.write_text("not a pdf")
    out = tmp_path / "out.pdf"

    assert PDFCompressor().compress_pdf(str(tmp_path / "nope.pdf"), str(out)) is False
    assert PDFCompressor().compress_pdf(str(junk), str(out)) is False
    assert PDFCompressor().compress_pdf(str(junk), str(out), max_size=1000) is False
    assert not out.exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_unknown_level_is_an_error(scan, tmp_path):
    with pytest.raises(ValueError):
        PDFCompressor().compress_pdf(scan, str(tmp_path / "out.pdf"), compression_level="extreme")


def test_batch_compress(tmp_path):
    folder = tmp_path / "scans"
    folder.mkdir()
    make_scan(folder / "a.pdf", [(A4, (1240, 1754))])
    make_scan(folder / "b.pdf", [(A4, (1240, 1754))])
    (folder / "notes.txt").write_text("ignored")

    results = PDFCompressor().batch_compress(str(folder), str(tmp_path / "out"))

    assert results == {"a.pdf": True, "b.pdf": True}
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["a_compressed.pdf", "b_compressed.pdf"]


@pytest.mark.parametrize("text,expected", [
    ("5MB", 5_000_000), ("800kb", 800_000), ("1.5 MB", 1_500_000), ("2m", 2_000_000), ("1234", 1234),
])
def test_parse_size(text, expected):
    assert parse_size(text) == expected


@pytest.mark.parametrize("text", ["banana", "5XB", "0MB", "-1MB", ""])
def test_parse_size_rejects_nonsense(text):
    with pytest.raises(ValueError):
        parse_size(text)


def test_default_output_path():
    assert default_output_path("docs/scan.pdf") == "docs/scan_compressed.pdf"
    assert default_output_path("docs/scan.pdf", "out") == "out/scan_compressed.pdf"


def run_cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["lossy-pdf", *args])
    try:
        main()
    except SystemExit as exit_:
        return exit_.code or 0
    return 0


def test_cli_with_trailing_size(scan, tmp_path, monkeypatch):
    assert run_cli(monkeypatch, scan, "400KB") == 0

    out = tmp_path / "scan_compressed.pdf"
    assert 0 < out.stat().st_size <= 400_000


def test_cli_several_inputs_into_a_folder_skips_compressed_copies(scan, tmp_path, monkeypatch):
    other = make_scan(tmp_path / "other.pdf", [(A4, (1240, 1754))])
    earlier = make_scan(tmp_path / "scan_compressed.pdf", [(A4, (1240, 1754))])
    out = tmp_path / "out"

    assert run_cli(monkeypatch, scan, other, earlier, "-o", str(out), "-l", "high") == 0

    assert sorted(p.name for p in out.iterdir()) == ["other_compressed.pdf", "scan_compressed.pdf"]


def test_cli_folder_input(tmp_path, monkeypatch):
    folder = tmp_path / "scans"
    folder.mkdir()
    make_scan(folder / "a.pdf", [(A4, (1240, 1754))])

    assert run_cli(monkeypatch, str(folder) + "/") == 0

    assert (tmp_path / "scans_compressed" / "a_compressed.pdf").exists()


def test_cli_reports_failure(tmp_path, monkeypatch):
    junk = tmp_path / "junk.pdf"
    junk.write_text("not a pdf")

    assert run_cli(monkeypatch, str(junk)) == 1
    assert run_cli(monkeypatch, str(tmp_path / "nope.pdf")) == 1
    assert run_cli(monkeypatch) == 2
