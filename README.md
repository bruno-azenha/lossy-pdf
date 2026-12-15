# lossy-pdf

Shrink a scanned PDF until it fits under an upload limit, without the file ever leaving your computer.

```bash
python pdf_compressor.py passport.pdf --max-size 5MB
```

## Why this exists

I live abroad and travel a lot, which means I keep being asked for the same thing: a full copy of my passport, every page, as a single PDF. Visa applications, residence permits, registrations with local authorities.

So I photograph all thirty-odd pages with my phone, merge them into one PDF, and go to upload it. That is when I find out the file is 20 MB or more and the portal accepts a fraction of that.

The obvious fix is an online PDF compressor. I had trouble finding one that actually did the job, and I was never comfortable with the idea anyway: it means uploading every page of my passport to a website I know nothing about.

So I wrote this for myself. It runs entirely on your own machine and nothing is uploaded anywhere. I have used it many times since, and I'm sharing it in case you are stuck at the same upload form.

It is a personal tool, built for this one job. It works on any scanned PDF, but scanned documents are all it is designed for.

## Install

Requires Python 3.9 or newer.

```bash
git clone https://github.com/bruno-azenha/lossy-pdf.git
cd lossy-pdf
pip install -r requirements.txt
```

## Usage

The compression is lossy: image quality is permanently reduced. The original file is never modified, so keep it.

```bash
# Best quality that fits within a size limit; writes compressed_passport.pdf next to the input
python pdf_compressor.py passport.pdf --max-size 5MB

# Or pick a fixed level, and choose the output path
python pdf_compressor.py passport.pdf -l high -o small.pdf

# Compress every PDF in a directory
python pdf_compressor.py -d ./scans -o ./scans_compressed --max-size 2MB

# See which libraries are installed
python pdf_compressor.py --check-deps
```

| Option | Meaning |
| --- | --- |
| `--max-size` | Target size per file, such as `5MB` or `800KB`. Overrides `--level` |
| `-l, --level` | `low`, `medium` (default) or `high` compression |
| `-o, --output` | Output file, or output directory in batch mode |
| `-d, --directory` | Input directory for batch mode |
| `-m, --method` | `auto` (default), `pymupdf` or `pypdf` |
| `-v, --verbose` | Log each page as it is processed |
| `--check-deps` | Report installed libraries and exit |

The exit code is non-zero if any file fails.

### Fitting a size limit

`--max-size` tries a range of settings and keeps the best-looking one that fits. Sizes are decimal (5MB is 5,000,000 bytes), so the result also fits a limit that was meant in the 1024-based sense.

- If the input already fits, it is copied unchanged.
- If even the lowest setting is too big, the smallest result is still written, an error is logged and the exit code is non-zero. At that point the document has to be split into parts.

### Fixed levels

| Level | Page long edge (PyMuPDF) | JPEG quality (PyMuPDF) | Image quality (pypdf) |
| --- | --- | --- | --- |
| `low` | 2400 px | 70 | 85 |
| `medium` | 1750 px | 50 | 75 |
| `high` | 1250 px | 30 | 60 |

On an A4 page, those long edges correspond to roughly 205, 150 and 107 DPI. `medium` keeps ordinary printed text readable; `high` is for when size matters more than small print.

### From Python

```python
from pdf_compressor import PDFCompressor, parse_size

compressor = PDFCompressor()

compressor.compress_pdf("passport.pdf", "small.pdf", max_size=parse_size("5MB"))
compressor.compress_pdf("passport.pdf", "small.pdf", compression_level="high")
print(compressor.compression_stats)

results = compressor.batch_compress("./scans", "./scans_compressed", compression_level="medium")
```

## How it works

There are two methods. `auto` uses PyMuPDF when it is installed and pypdf otherwise.

**PyMuPDF (default).** Each page is rendered to a JPEG with a fixed long edge in pixels, and placed on a new page of the same dimensions as the original. The pixel size is independent of the page's size in points, so oddly sized phone scans come out at the same resolution as A4 ones. A scanned page is never rendered above the resolution of the scan itself.

Because every page becomes one image, selectable text and vector graphics are flattened, and links, bookmarks and form fields are dropped. The tool warns when a file contained selectable text.

**pypdf.** Embedded images are re-encoded in place at a lower JPEG quality, without changing their pixel dimensions. Text, vectors and document structure are preserved, and the size reduction is smaller. Use `-m pypdf` for documents that mix real text with images. It does not support `--max-size`.

## What to expect

Results depend heavily on the source file.

- My own multi-page phone scans of 16–25 MB came out about 75–78% smaller at a resolution equivalent to `medium`.
- A PDF that is mostly text, or already well compressed, can come out *larger* at a fixed level with the PyMuPDF method. The tool warns when that happens.

Not a good fit for:

- documents where the original image quality must be kept
- PDFs whose text needs to stay searchable (use `-m pypdf`)
- scans with very fine detail you still need to read

Always open the result and check that it is readable before you submit it.

## Demo

`demo.py` generates synthetic scanned PDFs in the current directory, compresses them at each level and in batch mode, then offers to delete what it created.

```bash
python demo.py
```

## Troubleshooting

- **"No compression libraries available"**: run `pip install -r requirements.txt`.
- **"PyMuPDF compression failed"**: the file may be password protected or corrupted. Try `-m pypdf`.
- **Output is not much smaller**: try `-l high` or `--max-size`. Files that are already compressed have little left to remove.

## License

MIT. See [LICENSE](LICENSE).
