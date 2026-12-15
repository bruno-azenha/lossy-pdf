"""
Shrink scanned PDFs by re-rendering each page as a JPEG.

Every page becomes a single image, so selectable text and vector graphics are
flattened. Page dimensions are preserved. Nothing leaves the machine.
"""

import argparse
import io
import logging
import os
import re
import shutil
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Dict, List, Optional

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

logger = logging.getLogger("lossy_pdf")

# Fixed levels: (long edge of each page in pixels, JPEG quality)
LEVELS = {
    'low': (2400, 70),
    'medium': (1750, 50),
    'high': (1250, 30),
}

# Settings tried when compressing to a target size, best quality first.
# Each step is smaller than the one before.
SIZE_LADDER = [
    (2400, 75), (2400, 60), (2000, 60), (1750, 55), (1750, 45),
    (1500, 45), (1250, 40), (1250, 30), (1000, 30), (1000, 20),
]

# At or below this long edge, small print starts to suffer
LOW_DETAIL_DIMENSION = 1250

# A scan counts as "the page" when one image covers at least this share of it
FULL_PAGE_IMAGE_COVERAGE = 0.8

_SIZE_UNITS = {'': 1, 'b': 1, 'k': 1000, 'kb': 1000, 'm': 1000**2, 'mb': 1000**2,
               'g': 1000**3, 'gb': 1000**3}


def parse_size(text: str) -> int:
    """
    Parse a size such as "5MB", "800kb" or "1.5 MB" into bytes.

    Units are decimal (1 MB = 1,000,000 bytes). That is the stricter reading,
    so the result also fits a limit that was meant as 1024-based.
    """
    match = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*', text)
    if not match or match.group(2).lower() not in _SIZE_UNITS:
        raise ValueError(f"Not a valid size: {text!r} (examples: 5MB, 800KB)")
    size = int(float(match.group(1)) * _SIZE_UNITS[match.group(2).lower()])
    if size <= 0:
        raise ValueError("Size must be greater than zero")
    return size


def format_size(size_bytes: float) -> str:
    """Format a size in decimal units, matching parse_size."""
    if abs(size_bytes) < 1000:
        return f"{size_bytes:.0f} B"
    size_bytes /= 1000.0
    for unit in ['KB', 'MB', 'GB']:
        if abs(size_bytes) < 1000.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1000.0
    return f"{size_bytes:.2f} TB"


def default_output_path(input_file: str, output_dir: Optional[str] = None) -> str:
    """scan.pdf -> scan_compressed.pdf, next to the input or in output_dir."""
    path = Path(input_file)
    folder = Path(output_dir) if output_dir else path.parent
    return str(folder / f"{path.stem}_compressed.pdf")


def _open_pdf(path: str) -> "pdfium.PdfDocument":
    try:
        return pdfium.PdfDocument(path)
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise ValueError("the PDF is password protected; remove the password first") from None
        raise ValueError("this is not a readable PDF file") from None


def _render_scale(page, max_dimension: int) -> float:
    """
    Scale (pixels per PDF point) at which to render a page.

    The long edge of the output is ``max_dimension`` pixels, whatever the
    page's size in points. A scanned page is never rendered above the
    resolution of the scan itself, since that adds bytes and no detail.
    """
    width, height = page.get_size()
    scale = max_dimension / max(width, height)

    for obj in page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = obj.get_bounds()
        box_width, box_height = right - left, top - bottom
        if box_width <= 0 or box_height <= 0:
            continue
        if box_width * box_height >= FULL_PAGE_IMAGE_COVERAGE * width * height:
            px_width, px_height = obj.get_px_size()
            scale = min(scale, max(px_width / box_width, px_height / box_height))
    return scale


def _render(input_path: str, output_path: str, max_dimension: int, jpeg_quality: int) -> int:
    """Write the re-rendered PDF and return how many pages held selectable text."""
    src = _open_pdf(input_path)
    out = pdfium.PdfDocument.new()
    pages_with_text = 0
    try:
        if len(src) == 0:
            raise ValueError("the PDF has no pages")

        for index in range(len(src)):
            page = src[index]
            width, height = page.get_size()

            if page.get_textpage().count_chars() > 0:
                pages_with_text += 1

            image = page.render(scale=_render_scale(page, max_dimension)).to_pil()
            if image.mode != "RGB":
                image = image.convert("RGB")
            jpeg = io.BytesIO()
            image.save(jpeg, "JPEG", quality=jpeg_quality, optimize=True)

            # Same page size as the original; only the pixel count changes
            new_page = out.new_page(width, height)
            picture = pdfium.PdfImage.new(out)
            picture.load_jpeg(jpeg, inline=True)
            picture.set_matrix(pdfium.PdfMatrix().scale(width, height))
            new_page.insert_obj(picture)
            new_page.gen_content()

            logger.debug(f"Page {index + 1}/{len(src)}: {image.width}x{image.height}px")

        out.save(output_path)
    finally:
        out.close()
        src.close()
    return pages_with_text


class PDFCompressor:
    """Compress scanned PDFs at a fixed level or down to a target size."""

    def __init__(self):
        self.compression_stats = {
            'original_size': 0,
            'compressed_size': 0,
            'compression_ratio': 0.0,
            'settings': '',
        }

    def compress_pdf(self, input_path: str, output_path: str,
                     compression_level: str = 'medium',
                     max_size: Optional[int] = None) -> bool:
        """
        Compress one PDF. The input file is never modified.

        Args:
            input_path: Path to input PDF
            output_path: Path to output PDF
            compression_level: 'low', 'medium' or 'high'
            max_size: Target size in bytes. When set, compression_level is
                ignored and the best quality that fits is used.

        Returns:
            bool: True on success. With max_size, False also means the target
            could not be reached; the smallest result is still written.
        """
        if compression_level not in LEVELS:
            raise ValueError(f"Unknown compression level: {compression_level!r}")
        if not os.path.isfile(input_path):
            logger.error(f"File not found: {input_path}")
            return False
        if os.path.abspath(input_path) == os.path.abspath(output_path):
            logger.error("The output would overwrite the original; choose a different output path")
            return False

        name = os.path.basename(input_path)
        original_size = os.path.getsize(input_path)
        self.compression_stats['original_size'] = original_size

        try:
            _open_pdf(input_path).close()  # fail early on anything that is not a usable PDF

            if max_size is not None:
                success, pages_with_text = self._compress_to_size(input_path, output_path, max_size)
            else:
                max_dimension, jpeg_quality = LEVELS[compression_level]
                pages_with_text = _render(input_path, output_path, max_dimension, jpeg_quality)
                self.compression_stats['settings'] = f'{max_dimension}px, quality {jpeg_quality}'
                success = True

                # Never hand back a file bigger than the one we were given
                if os.path.getsize(output_path) >= original_size:
                    shutil.copyfile(input_path, output_path)
                    self.compression_stats['settings'] = 'unchanged copy'
                    pages_with_text = 0
                    logger.warning(
                        f"{name} is already compact: compressing it would make it "
                        "bigger, so the output is an unchanged copy"
                    )
        except (ValueError, OSError, pdfium.PdfiumError) as e:
            logger.error(f"Could not compress {name}: {e}")
            return False

        if pages_with_text:
            logger.warning(
                f"{pages_with_text} page(s) contained selectable text, which is now "
                "part of the image and can no longer be selected or searched"
            )

        compressed_size = os.path.getsize(output_path)
        ratio = (original_size - compressed_size) / original_size * 100 if original_size else 0.0
        self.compression_stats['compressed_size'] = compressed_size
        self.compression_stats['compression_ratio'] = ratio

        logger.info(
            f"{name}: {format_size(original_size)} -> {format_size(compressed_size)} "
            f"({abs(ratio):.0f}% {'smaller' if ratio >= 0 else 'larger'})"
        )
        logger.info(f"Saved as {output_path}")
        logger.debug(f"Settings: {self.compression_stats['settings']}")
        return success

    def _compress_to_size(self, input_path: str, output_path: str, max_size: int):
        """
        Write the best-quality result that fits within max_size bytes.

        Returns (fits, pages_with_text). If even the lowest setting is too
        large, that smallest file is still written and fits is False.
        """
        target = format_size(max_size)
        if os.path.getsize(input_path) <= max_size:
            logger.info(f"Already within {target}; copying it unchanged")
            shutil.copyfile(input_path, output_path)
            self.compression_stats['settings'] = 'unchanged copy'
            return True, 0

        attempts = {}  # ladder index -> (temporary path, size)
        try:
            pages_with_text = 0
            lo, hi = 0, len(SIZE_LADDER) - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                max_dimension, jpeg_quality = SIZE_LADDER[mid]
                tmp_path = f"{output_path}.{mid}.tmp"
                attempts[mid] = (tmp_path, None)
                pages_with_text = _render(input_path, tmp_path, max_dimension, jpeg_quality)
                size = os.path.getsize(tmp_path)
                attempts[mid] = (tmp_path, size)
                logger.info(f"  tried {max_dimension}px at quality {jpeg_quality}: {format_size(size)}")
                if size <= max_size:
                    hi = mid - 1
                else:
                    lo = mid + 1

            fitting = [i for i, (_, size) in attempts.items() if size <= max_size]
            # Nothing fitting means every step was too big, and the last one tried is the smallest
            chosen = min(fitting) if fitting else max(attempts)
            os.replace(attempts[chosen][0], output_path)

            max_dimension, jpeg_quality = SIZE_LADDER[chosen]
            self.compression_stats['settings'] = f'{max_dimension}px, quality {jpeg_quality}'

            if not fitting:
                logger.error(
                    f"Could not get within {target}: the smallest result is "
                    f"{format_size(attempts[chosen][1])}. It was written anyway. "
                    "Splitting the PDF into parts is the remaining option."
                )
            elif max_dimension <= LOW_DETAIL_DIMENSION:
                logger.warning(
                    "It took heavy compression to fit. Open the result and check "
                    "that small print is still readable."
                )
            return bool(fitting), pages_with_text
        finally:
            for tmp_path, _ in attempts.values():
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

    def batch_compress(self, input_dir: str, output_dir: str,
                       compression_level: str = 'medium',
                       max_size: Optional[int] = None) -> Dict[str, bool]:
        """
        Compress every PDF in a folder into output_dir.

        Returns:
            Dict mapping filenames to success status
        """
        if not os.path.isdir(input_dir):
            logger.error(f"Folder not found: {input_dir}")
            return {}

        pdf_files = sorted(f for f in os.listdir(input_dir) if f.lower().endswith('.pdf'))
        if not pdf_files:
            logger.warning(f"No PDF files found in {input_dir}")
            return {}

        os.makedirs(output_dir, exist_ok=True)
        results = {}
        total_original = total_compressed = 0

        for filename in pdf_files:
            input_path = os.path.join(input_dir, filename)
            results[filename] = self.compress_pdf(
                input_path, default_output_path(input_path, output_dir),
                compression_level, max_size
            )
            if results[filename]:
                total_original += self.compression_stats['original_size']
                total_compressed += self.compression_stats['compressed_size']

        if total_original:
            saved = (total_original - total_compressed) / total_original * 100
            logger.info(
                f"Folder done: {sum(results.values())} of {len(pdf_files)} files compressed, "
                f"{format_size(total_original)} -> {format_size(total_compressed)} ({saved:.0f}% smaller)"
            )
        return results


def _size_argument(text: str) -> int:
    try:
        return parse_size(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def _pop_trailing_size(inputs: List[str]) -> Optional[int]:
    """Support `lossy-pdf scan.pdf 5MB`: a last argument that is a size, not a file."""
    if len(inputs) < 2 or os.path.exists(inputs[-1]) or not inputs[-1][-1:].isalpha():
        return None
    try:
        size = parse_size(inputs[-1])
    except ValueError:
        return None
    inputs.pop()
    return size


def _version() -> str:
    try:
        return version("lossy-pdf")
    except PackageNotFoundError:
        return "unknown"


def main():
    """Command-line interface."""
    parser = argparse.ArgumentParser(
        prog="lossy-pdf",
        description="Shrink scanned PDFs on your own computer. Originals are never modified.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s passport.pdf                  # Writes passport_compressed.pdf next to it
  %(prog)s passport.pdf 5MB              # Best quality that fits in 5 MB
  %(prog)s a.pdf b.pdf 2MB               # Several files at once
  %(prog)s ./scans                       # Every PDF in a folder
  %(prog)s passport.pdf -l high -o small.pdf
        """
    )
    parser.add_argument('inputs', nargs='*', metavar='INPUT',
                        help='PDF files or folders. A size at the end (5MB) works like --max-size')
    parser.add_argument('-o', '--output',
                        help='Output file (one input) or output folder (several inputs)')
    parser.add_argument('-l', '--level', choices=list(LEVELS), default='medium',
                        help='Compression level when no size is given (default: medium)')
    parser.add_argument('--max-size', metavar='SIZE', type=_size_argument,
                        help='Target size per file, e.g. 5MB. Uses the best quality '
                             'that fits and ignores --level')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Show details for each step')
    parser.add_argument('--version', action='version', version=f'%(prog)s {_version()}')

    args = parser.parse_intermixed_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format='%(message)s')

    inputs = list(args.inputs)
    if args.max_size is None:
        args.max_size = _pop_trailing_size(inputs)

    if not inputs:
        parser.print_help()
        sys.exit(2)

    missing = [path for path in inputs if not os.path.exists(path)]
    if missing:
        for path in missing:
            logger.error(f"File not found: {path}")
        sys.exit(1)

    # With one file, -o names the output file. Otherwise it names a folder.
    single_file = len(inputs) == 1 and not os.path.isdir(inputs[0])
    output_dir = None
    if args.output and (not single_file or os.path.isdir(args.output)):
        output_dir = args.output
        os.makedirs(output_dir, exist_ok=True)

    compressor = PDFCompressor()
    failed = 0

    try:
        for path in inputs:
            if os.path.isdir(path):
                target_dir = output_dir or f"{os.path.normpath(path)}_compressed"
                results = compressor.batch_compress(path, target_dir, args.level, args.max_size)
                failed += sum(1 for ok in results.values() if not ok)
            elif not single_file and Path(path).stem.endswith('_compressed'):
                logger.info(f"Skipping {path}: it is already a compressed copy")
            else:
                if single_file and args.output and not output_dir:
                    output_file = args.output
                else:
                    output_file = default_output_path(path, output_dir)
                if not compressor.compress_pdf(path, output_file, args.level, args.max_size):
                    failed += 1
    except KeyboardInterrupt:
        logger.info("Cancelled")
        sys.exit(1)

    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
