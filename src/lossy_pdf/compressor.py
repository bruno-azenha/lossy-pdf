#!/usr/bin/env python3
"""
PDF Compressor for Scanned Documents

A comprehensive tool for compressing PDF files containing scanned images
using multiple compression techniques including lossy image compression,
page scaling, and content stream compression.

License: MIT
"""

import os
import re
import sys
import shutil
import argparse
from pathlib import Path
from typing import Dict, Any, Optional
import logging

try:
    try:
        import pymupdf as fitz  # PyMuPDF 1.24.3 and newer
    except ImportError:
        import fitz  # older PyMuPDF
    PYMUPDF_AVAILABLE = True
except ImportError:
    PYMUPDF_AVAILABLE = False

try:
    from pypdf import PdfWriter, PdfReader
    from pypdf.errors import PdfReadError, DependencyError
    PYPDF_AVAILABLE = True
except ImportError:
    PYPDF_AVAILABLE = False

try:
    import PIL  # noqa: F401  (pypdf needs Pillow to re-encode images)
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

# A scan counts as "the page" when one image covers at least this share of it.
FULL_PAGE_IMAGE_COVERAGE = 0.8

# Settings tried when compressing to a target size, best quality first:
# (long edge in pixels, JPEG quality). Each step is smaller than the one before.
SIZE_LADDER = [
    (2400, 75), (2400, 60), (2000, 60), (1750, 55), (1750, 45),
    (1500, 45), (1250, 40), (1250, 30), (1000, 30), (1000, 20),
]

# At or below this long edge, small print starts to suffer
LOW_DETAIL_DIMENSION = 1250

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

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(message)s'
)
logger = logging.getLogger(__name__)


class PDFCompressor:
    """Main PDF compression class with multiple compression strategies."""

    def __init__(self):
        self.compression_stats = {
            'original_size': 0,
            'compressed_size': 0,
            'compression_ratio': 0.0,
            'method_used': ''
        }
        self._pages_with_text = 0

    def get_file_size(self, filepath: str) -> int:
        """Get file size in bytes."""
        return os.path.getsize(filepath)

    def format_file_size(self, size_bytes: int) -> str:
        """Format file size in human-readable format (decimal units, as parse_size)."""
        if abs(size_bytes) < 1000:
            return f"{size_bytes:.0f} B"
        size_bytes /= 1000.0
        for unit in ['KB', 'MB', 'GB']:
            if abs(size_bytes) < 1000.0:
                return f"{size_bytes:.2f} {unit}"
            size_bytes /= 1000.0
        return f"{size_bytes:.2f} TB"

    def _render_scale(self, page, max_dimension: int) -> float:
        """
        Scale (pixels per PDF point) at which to render a page.

        The long edge of the output is ``max_dimension`` pixels, whatever the
        page's size in points. A scanned page is never rendered above the
        resolution of the scan itself, since that adds bytes and no detail.
        """
        long_edge = max(page.rect.width, page.rect.height)
        if long_edge <= 0:
            return 1.0
        scale = max_dimension / long_edge

        page_area = page.rect.width * page.rect.height
        for info in page.get_image_info():
            bbox = fitz.Rect(info["bbox"])
            if bbox.is_empty or page_area <= 0:
                continue
            if bbox.get_area() / page_area >= FULL_PAGE_IMAGE_COVERAGE:
                native = max(info["width"] / bbox.width, info["height"] / bbox.height)
                scale = min(scale, native)
        return scale

    def compress_with_pymupdf(self, input_path: str, output_path: str,
                             max_dimension: int = 1750, jpeg_quality: int = 50) -> bool:
        """
        Compress PDF using PyMuPDF by re-rendering each page as a JPEG.

        Every page becomes a single image, so selectable text and vector
        graphics are flattened. Page dimensions are preserved.

        Args:
            input_path: Path to input PDF
            output_path: Path to output PDF
            max_dimension: Long edge of each rendered page, in pixels
            jpeg_quality: JPEG quality (1-100)

        Returns:
            bool: Success status
        """
        if not PYMUPDF_AVAILABLE:
            logger.error("PyMuPDF is not available")
            return False

        try:
            logger.debug(f"Compressing with PyMuPDF (max dimension: {max_dimension}px, quality: {jpeg_quality})")
            pages_with_text = self._render_pymupdf(input_path, output_path, max_dimension, jpeg_quality)
            self._pages_with_text = pages_with_text

            self.compression_stats['method_used'] = 'PyMuPDF'
            logger.debug("PyMuPDF compression completed successfully")
            return True

        except Exception as e:
            logger.error(f"Could not compress {os.path.basename(input_path)}: {e}")
            return False

    def _render_pymupdf(self, input_path: str, output_path: str,
                        max_dimension: int, jpeg_quality: int) -> int:
        """Write the re-rendered PDF and return how many pages held selectable text."""
        doc = fitz.open(input_path)
        new_doc = fitz.open()
        pages_with_text = 0
        try:
            if not doc.is_pdf:
                raise ValueError("this is not a PDF file")
            if doc.needs_pass:
                raise ValueError("the PDF is password protected; remove the password first")
            for page_num in range(len(doc)):
                page = doc.load_page(page_num)

                if page.get_text().strip():
                    pages_with_text += 1

                scale = self._render_scale(page, max_dimension)
                pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                img_bytes = pix.tobytes("jpeg", jpg_quality=jpeg_quality)

                # Same page size as the original; only the pixel count changes
                new_page = new_doc.new_page(width=page.rect.width, height=page.rect.height)
                new_page.insert_image(new_page.rect, stream=img_bytes)

                logger.debug(f"Processed page {page_num + 1}/{len(doc)} ({pix.width}x{pix.height}px)")

            new_doc.save(output_path, garbage=4, deflate=True)
        finally:
            new_doc.close()
            doc.close()
        return pages_with_text

    def _warn_flattened_text(self, pages_with_text: int) -> None:
        if pages_with_text:
            logger.warning(
                f"{pages_with_text} page(s) contained selectable text, which is now "
                "part of the image and can no longer be selected or searched"
            )

    def compress_to_size(self, input_path: str, output_path: str, max_size: int) -> bool:
        """
        Compress with PyMuPDF at the best quality that fits within ``max_size`` bytes.

        Searches SIZE_LADDER for the first setting whose output fits. If even
        the lowest setting is too large, that smallest file is still written
        and False is returned.

        Args:
            input_path: Path to input PDF
            output_path: Path to output PDF
            max_size: Largest acceptable output size, in bytes

        Returns:
            bool: True if the output fits within max_size
        """
        if not PYMUPDF_AVAILABLE:
            logger.error("PyMuPDF is not available")
            return False

        target = self.format_file_size(max_size)
        if self.get_file_size(input_path) <= max_size:
            logger.info(f"Input is already within {target}; copying it unchanged")
            if os.path.abspath(input_path) != os.path.abspath(output_path):
                shutil.copyfile(input_path, output_path)
            self.compression_stats['method_used'] = 'none (already within target)'
            return True

        attempts = {}  # ladder index -> (temporary path, size)
        try:
            pages_with_text = 0
            lo, hi = 0, len(SIZE_LADDER) - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                max_dimension, jpeg_quality = SIZE_LADDER[mid]
                tmp_path = f"{output_path}.{mid}.tmp"
                attempts[mid] = (tmp_path, None)
                pages_with_text = self._render_pymupdf(input_path, tmp_path, max_dimension, jpeg_quality)
                size = self.get_file_size(tmp_path)
                attempts[mid] = (tmp_path, size)
                logger.info(f"  tried {max_dimension}px at quality {jpeg_quality}: {self.format_file_size(size)}")
                if size <= max_size:
                    hi = mid - 1
                else:
                    lo = mid + 1

            fitting = [i for i, (_, size) in attempts.items() if size <= max_size]
            # Nothing fitting means every step was too big, and the last one tried is the smallest
            chosen = min(fitting) if fitting else max(attempts)
            os.replace(attempts[chosen][0], output_path)
            self._pages_with_text = pages_with_text

            max_dimension, jpeg_quality = SIZE_LADDER[chosen]
            self.compression_stats['method_used'] = f'PyMuPDF ({max_dimension}px, quality {jpeg_quality})'

            if not fitting:
                logger.error(
                    f"Could not get within {target}: the smallest result is "
                    f"{self.format_file_size(attempts[chosen][1])}. It was written anyway. "
                    "Splitting the PDF into parts is the remaining option."
                )
                return False
            if max_dimension <= LOW_DETAIL_DIMENSION:
                logger.warning(
                    "It took heavy compression to fit. Open the result and check "
                    "that small print is still readable."
                )
            return True

        except Exception as e:
            logger.error(f"Could not compress {os.path.basename(input_path)}: {e}")
            return False
        finally:
            for tmp_path, _ in attempts.values():
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

    def compress_with_pypdf(self, input_path: str, output_path: str,
                           image_quality: int = 80) -> bool:
        """
        Compress PDF using pypdf with image quality reduction and content compression.

        Args:
            input_path: Path to input PDF
            output_path: Path to output PDF
            image_quality: Image quality (1-100)

        Returns:
            bool: Success status
        """
        if not PYPDF_AVAILABLE:
            logger.error("pypdf is not available")
            return False

        try:
            logger.debug(f"Compressing with pypdf (quality: {image_quality})")

            try:
                reader = PdfReader(input_path)
            except DependencyError:
                # pypdf asks for an extra library only to open encrypted files
                raise ValueError("the PDF is password protected; remove the password first")
            if reader.is_encrypted:
                raise ValueError("the PDF is password protected; remove the password first")
            writer = PdfWriter()

            # Pages must belong to the writer before their content can be changed
            for page in reader.pages:
                writer.add_page(page)

            total_pages = len(writer.pages)
            for page_num, page in enumerate(writer.pages):
                # Reduce image quality if images are present
                for img in page.images:
                    try:
                        img.replace(img.image, quality=image_quality)
                    except Exception as e:
                        logger.warning(f"Could not compress image on page {page_num + 1}: {e}")

                # Compress content streams (lossless)
                page.compress_content_streams()

                logger.debug(f"Processed page {page_num + 1}/{total_pages}")

            # Remove duplicate objects and orphaned objects
            writer.compress_identical_objects()

            # Write the compressed PDF
            with open(output_path, 'wb') as output_file:
                writer.write(output_file)

            self.compression_stats['method_used'] = 'pypdf'
            logger.debug("pypdf compression completed successfully")
            return True

        except PdfReadError as e:
            logger.error(f"Could not read {os.path.basename(input_path)}: {e}")
            return False
        except Exception as e:
            logger.error(f"Could not compress {os.path.basename(input_path)}: {e}")
            return False

    def compress_pdf(self, input_path: str, output_path: str,
                    compression_level: str = 'medium',
                    method: str = 'auto',
                    max_size: Optional[int] = None) -> bool:
        """
        Main compression method that selects the best available technique.

        Args:
            input_path: Path to input PDF
            output_path: Path to output PDF
            compression_level: 'low', 'medium', 'high'
            method: 'auto', 'pymupdf', 'pypdf'
            max_size: Target size in bytes. When set, compression_level is
                ignored and the best quality that fits is used (PyMuPDF only).

        Returns:
            bool: Success status
        """
        if not os.path.exists(input_path):
            logger.error(f"File not found: {input_path}")
            return False
        if os.path.abspath(input_path) == os.path.abspath(output_path):
            logger.error("The output would overwrite the original; choose a different output path")
            return False

        self._pages_with_text = 0

        # Record original file size
        self.compression_stats['original_size'] = self.get_file_size(input_path)

        # Set compression parameters based on level
        params = self._get_compression_params(compression_level)

        # Determine method to use
        if method == 'auto':
            if PYMUPDF_AVAILABLE:
                method = 'pymupdf'
            elif PYPDF_AVAILABLE:
                method = 'pypdf'
            else:
                logger.error("No compression libraries available. Please install PyMuPDF or pypdf.")
                return False

        # Perform compression
        success = False
        if max_size is not None:
            if method != 'pymupdf' or not PYMUPDF_AVAILABLE:
                logger.error("A target size needs the PyMuPDF method")
                return False
            success = self.compress_to_size(input_path, output_path, max_size)
        elif method == 'pymupdf' and PYMUPDF_AVAILABLE:
            success = self.compress_with_pymupdf(
                input_path, output_path,
                params['max_dimension'], params['jpeg_quality']
            )
        elif method == 'pypdf' and PYPDF_AVAILABLE:
            success = self.compress_with_pypdf(
                input_path, output_path,
                params['image_quality']
            )
        else:
            logger.error(f"Requested method '{method}' is not available")
            return False

        if success and os.path.exists(output_path):
            original_size = self.compression_stats['original_size']

            # Never hand back a file bigger than the one we were given
            if max_size is None and self.get_file_size(output_path) >= original_size:
                shutil.copyfile(input_path, output_path)
                self.compression_stats['method_used'] = 'none (already compact)'
                logger.warning(
                    f"{os.path.basename(input_path)} is already compact: compressing it would "
                    "make it bigger, so the output is an unchanged copy"
                )
            else:
                self._warn_flattened_text(self._pages_with_text)

            compressed_size = self.get_file_size(output_path)
            self.compression_stats['compressed_size'] = compressed_size
            if original_size > 0:
                self.compression_stats['compression_ratio'] = (
                    (original_size - compressed_size) / original_size * 100
                )

            self._log_compression_results(input_path, output_path)
            return True

        return False

    def _get_compression_params(self, level: str) -> Dict[str, Any]:
        """Get compression parameters based on compression level."""
        params = {
            'low': {
                'max_dimension': 2400,
                'jpeg_quality': 70,
                'image_quality': 85
            },
            'medium': {
                'max_dimension': 1750,
                'jpeg_quality': 50,
                'image_quality': 75
            },
            'high': {
                'max_dimension': 1250,
                'jpeg_quality': 30,
                'image_quality': 60
            }
        }
        return params.get(level, params['medium'])

    def _log_compression_results(self, input_path: str, output_path: str):
        """Log compression results."""
        stats = self.compression_stats
        ratio = stats['compression_ratio']
        logger.info(
            f"{os.path.basename(input_path)}: "
            f"{self.format_file_size(stats['original_size'])} -> "
            f"{self.format_file_size(stats['compressed_size'])} "
            f"({abs(ratio):.0f}% {'smaller' if ratio >= 0 else 'larger'})"
        )
        logger.info(f"Saved as {output_path}")
        logger.debug(f"Method used: {stats['method_used']}")

    def batch_compress(self, input_dir: str, output_dir: str,
                      compression_level: str = 'medium',
                      method: str = 'auto',
                      max_size: Optional[int] = None) -> Dict[str, bool]:
        """
        Compress all PDF files in a directory.

        Args:
            input_dir: Directory containing PDF files
            output_dir: Directory to save compressed files
            compression_level: Compression level
            method: Compression method
            max_size: Target size in bytes for each file (see compress_pdf)

        Returns:
            Dict mapping filenames to success status
        """
        if not os.path.exists(input_dir):
            logger.error(f"Input directory does not exist: {input_dir}")
            return {}

        # Create output directory if it doesn't exist
        os.makedirs(output_dir, exist_ok=True)

        # Find all PDF files
        pdf_files = [f for f in os.listdir(input_dir) if f.lower().endswith('.pdf')]

        if not pdf_files:
            logger.warning(f"No PDF files found in {input_dir}")
            return {}

        results = {}
        total_original_size = 0
        total_compressed_size = 0

        logger.debug(f"Found {len(pdf_files)} PDF files to compress")

        for filename in pdf_files:
            input_path = os.path.join(input_dir, filename)
            output_filename = f"compressed_{filename}"
            output_path = os.path.join(output_dir, output_filename)

            logger.debug(f"Processing: {filename}")

            success = self.compress_pdf(
                input_path, output_path,
                compression_level, method, max_size
            )

            results[filename] = success

            if success:
                total_original_size += self.compression_stats['original_size']
                total_compressed_size += self.compression_stats['compressed_size']

        # Log batch results
        if total_original_size > 0:
            total_savings = total_original_size - total_compressed_size
            total_ratio = (total_savings / total_original_size) * 100

            logger.info(
                f"Folder done: {sum(results.values())} of {len(pdf_files)} files compressed, "
                f"{self.format_file_size(total_original_size)} -> "
                f"{self.format_file_size(total_compressed_size)} ({total_ratio:.0f}% smaller)"
            )

        return results


def check_dependencies(report_all: bool = True) -> bool:
    """Check dependencies. Reports only problems unless report_all is set."""
    found = logger.info if report_all else logger.debug

    if PYMUPDF_AVAILABLE:
        found("ok       PyMuPDF - recommended method, needed for --max-size")
    else:
        logger.warning("missing  PyMuPDF - install with: pip install PyMuPDF")

    if PYPDF_AVAILABLE:
        found("ok       pypdf - fallback method that keeps text selectable")
    else:
        found("missing  pypdf (optional) - install with: pip install pypdf")

    if PIL_AVAILABLE:
        found("ok       Pillow - lets pypdf re-encode images")
    else:
        found("missing  Pillow (optional) - install with: pip install Pillow")

    if not (PYMUPDF_AVAILABLE or PYPDF_AVAILABLE):
        logger.error("Nothing to compress with. Run: pip install PyMuPDF")
        return False

    return True


def default_output_path(input_file: str, output_dir: Optional[str] = None) -> str:
    """passport.pdf -> passport_compressed.pdf, next to the input or in output_dir."""
    path = Path(input_file)
    folder = Path(output_dir) if output_dir else path.parent
    return str(folder / f"{path.stem}_compressed.pdf")


def _size_argument(text: str) -> int:
    try:
        return parse_size(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def _pop_trailing_size(inputs: list) -> Optional[int]:
    """Support `lossy-pdf passport.pdf 5MB`: a last argument that is a size, not a file."""
    if len(inputs) < 2 or os.path.exists(inputs[-1]) or not inputs[-1][-1:].isalpha():
        return None
    try:
        size = parse_size(inputs[-1])
    except ValueError:
        return None
    inputs.pop()
    return size


def main():
    """Main function with command-line interface."""
    parser = argparse.ArgumentParser(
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
    parser.add_argument('-d', '--directory', help='Folder of PDFs (same as passing it as INPUT)')
    parser.add_argument('-l', '--level',
                       choices=['low', 'medium', 'high'],
                       default='medium',
                       help='Compression level (default: medium)')
    parser.add_argument('-m', '--method',
                       choices=['auto', 'pymupdf', 'pypdf'],
                       default='auto',
                       help='Compression method (default: auto)')
    parser.add_argument('--max-size', metavar='SIZE', type=_size_argument,
                       help='Target size per file, e.g. 5MB. Uses the best quality '
                            'that fits and ignores --level')
    parser.add_argument('-v', '--verbose', action='store_true',
                       help='Show details for each step')
    parser.add_argument('--check-deps', action='store_true',
                       help='Check installed libraries and exit')

    args = parser.parse_intermixed_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    if args.check_deps:
        sys.exit(0 if check_dependencies() else 1)

    inputs = list(args.inputs)
    if args.directory:
        inputs.append(args.directory)
    if args.max_size is None:
        args.max_size = _pop_trailing_size(inputs)

    if not inputs:
        parser.print_help()
        sys.exit(2)
    if args.max_size and args.method == 'pypdf':
        parser.error("--max-size needs the PyMuPDF method; drop -m pypdf")

    missing = [path for path in inputs if not os.path.exists(path)]
    if missing:
        for path in missing:
            logger.error(f"File not found: {path}")
        sys.exit(1)

    if not check_dependencies(report_all=False):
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
                results = compressor.batch_compress(
                    path, target_dir,
                    args.level, args.method, args.max_size
                )
                failed += sum(1 for ok in results.values() if not ok)
            elif not single_file and Path(path).stem.endswith('_compressed'):
                logger.info(f"Skipping {path}: it is already a compressed copy")
            else:
                if single_file and args.output and not output_dir:
                    output_file = args.output
                else:
                    output_file = default_output_path(path, output_dir)
                if not compressor.compress_pdf(
                    path, output_file,
                    args.level, args.method, args.max_size
                ):
                    failed += 1

    except KeyboardInterrupt:
        logger.info("Cancelled")
        sys.exit(1)
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        sys.exit(1)

    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
