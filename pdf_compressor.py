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
    import fitz  # PyMuPDF
    PYMUPDF_AVAILABLE = True
except ImportError:
    PYMUPDF_AVAILABLE = False

try:
    from pypdf import PdfWriter, PdfReader
    from pypdf.errors import PdfReadError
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
    format='%(asctime)s - %(levelname)s - %(message)s'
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

    def get_file_size(self, filepath: str) -> int:
        """Get file size in bytes."""
        return os.path.getsize(filepath)

    def format_file_size(self, size_bytes: int) -> str:
        """Format file size in human-readable format (decimal units, as parse_size)."""
        for unit in ['B', 'KB', 'MB', 'GB']:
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
            logger.info(f"Compressing with PyMuPDF (max dimension: {max_dimension}px, quality: {jpeg_quality})")
            pages_with_text = self._render_pymupdf(input_path, output_path, max_dimension, jpeg_quality)
            self._warn_flattened_text(pages_with_text)

            self.compression_stats['method_used'] = 'PyMuPDF'
            logger.info("PyMuPDF compression completed successfully")
            return True

        except Exception as e:
            logger.error(f"PyMuPDF compression failed: {str(e)}")
            return False

    def _render_pymupdf(self, input_path: str, output_path: str,
                        max_dimension: int, jpeg_quality: int) -> int:
        """Write the re-rendered PDF and return how many pages held selectable text."""
        doc = fitz.open(input_path)
        new_doc = fitz.open()
        pages_with_text = 0
        try:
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
                logger.info(f"Tried {max_dimension}px at quality {jpeg_quality}: {self.format_file_size(size)}")
                if size <= max_size:
                    hi = mid - 1
                else:
                    lo = mid + 1

            fitting = [i for i, (_, size) in attempts.items() if size <= max_size]
            # Nothing fitting means every step was too big, and the last one tried is the smallest
            chosen = min(fitting) if fitting else max(attempts)
            os.replace(attempts[chosen][0], output_path)
            self._warn_flattened_text(pages_with_text)

            max_dimension, jpeg_quality = SIZE_LADDER[chosen]
            self.compression_stats['method_used'] = f'PyMuPDF ({max_dimension}px, quality {jpeg_quality})'

            if not fitting:
                logger.error(
                    f"Could not get within {target}: the smallest result is "
                    f"{self.format_file_size(attempts[chosen][1])}. It was written anyway. "
                    "Splitting the PDF into parts is the remaining option."
                )
                return False
            return True

        except Exception as e:
            logger.error(f"PyMuPDF compression failed: {str(e)}")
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
            logger.info(f"Compressing with pypdf (quality: {image_quality})")

            reader = PdfReader(input_path)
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
            writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)

            # Write the compressed PDF
            with open(output_path, 'wb') as output_file:
                writer.write(output_file)

            self.compression_stats['method_used'] = 'pypdf'
            logger.info("pypdf compression completed successfully")
            return True

        except PdfReadError as e:
            logger.error(f"PDF read error: {str(e)}")
            return False
        except Exception as e:
            logger.error(f"pypdf compression failed: {str(e)}")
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
            logger.error(f"Input file does not exist: {input_path}")
            return False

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
            # Calculate compression statistics
            self.compression_stats['compressed_size'] = self.get_file_size(output_path)
            original_size = self.compression_stats['original_size']
            compressed_size = self.compression_stats['compressed_size']

            if original_size > 0:
                self.compression_stats['compression_ratio'] = (
                    (original_size - compressed_size) / original_size * 100
                )

            # Log results
            self._log_compression_results()
            if compressed_size >= original_size and max_size is None:
                logger.warning(
                    "Output is not smaller than the input; this PDF is probably "
                    "already well compressed. Keep the original."
                )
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

    def _log_compression_results(self):
        """Log compression results."""
        stats = self.compression_stats
        logger.info("=" * 50)
        logger.info("COMPRESSION RESULTS")
        logger.info("=" * 50)
        logger.info(f"Method used: {stats['method_used']}")
        logger.info(f"Original size: {self.format_file_size(stats['original_size'])}")
        logger.info(f"Compressed size: {self.format_file_size(stats['compressed_size'])}")
        logger.info(f"Space saved: {self.format_file_size(stats['original_size'] - stats['compressed_size'])}")
        logger.info(f"Compression ratio: {stats['compression_ratio']:.1f}%")
        logger.info("=" * 50)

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

        logger.info(f"Found {len(pdf_files)} PDF files to compress")

        for filename in pdf_files:
            input_path = os.path.join(input_dir, filename)
            output_filename = f"compressed_{filename}"
            output_path = os.path.join(output_dir, output_filename)

            logger.info(f"Processing: {filename}")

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

            logger.info("=" * 50)
            logger.info("BATCH COMPRESSION SUMMARY")
            logger.info("=" * 50)
            logger.info(f"Files processed: {len(pdf_files)}")
            logger.info(f"Successful: {sum(results.values())}")
            logger.info(f"Failed: {len(pdf_files) - sum(results.values())}")
            logger.info(f"Total original size: {self.format_file_size(total_original_size)}")
            logger.info(f"Total compressed size: {self.format_file_size(total_compressed_size)}")
            logger.info(f"Total space saved: {self.format_file_size(total_savings)}")
            logger.info(f"Overall compression ratio: {total_ratio:.1f}%")
            logger.info("=" * 50)

        return results


def check_dependencies():
    """Check and report available dependencies."""
    logger.info("Checking dependencies...")

    if PYMUPDF_AVAILABLE:
        logger.info("✓ PyMuPDF (fitz) is available - advanced compression supported")
    else:
        logger.warning("✗ PyMuPDF (fitz) not found - install with: pip install PyMuPDF")

    if PYPDF_AVAILABLE:
        logger.info("✓ pypdf is available - basic compression supported")
    else:
        logger.warning("✗ pypdf not found - install with: pip install pypdf")

    if PIL_AVAILABLE:
        logger.info("✓ Pillow is available - image processing supported")
    else:
        logger.warning("✗ Pillow not found - install with: pip install Pillow")

    if not (PYMUPDF_AVAILABLE or PYPDF_AVAILABLE):
        logger.error("No compression libraries available!")
        logger.error("Please install at least one of: PyMuPDF, pypdf")
        return False

    return True


def _size_argument(text: str) -> int:
    try:
        return parse_size(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def main():
    """Main function with command-line interface."""
    parser = argparse.ArgumentParser(
        description="Compress PDF files containing scanned images",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s input.pdf                          # Compress with default settings
  %(prog)s input.pdf -o compressed.pdf       # Specify output file
  %(prog)s input.pdf -l high                 # High compression
  %(prog)s input.pdf --max-size 5MB          # Best quality that fits in 5 MB
  %(prog)s -d /path/to/pdfs -o /path/out     # Batch compress directory
  %(prog)s input.pdf -m pypdf                # Force specific method
        """
    )

    parser.add_argument('input', nargs='?', help='Input PDF file or directory')
    parser.add_argument('-o', '--output', help='Output file or directory')
    parser.add_argument('-d', '--directory', help='Input directory for batch processing')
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
                       help='Enable verbose logging')
    parser.add_argument('--check-deps', action='store_true',
                       help='Check available dependencies and exit')

    args = parser.parse_args()

    # Set logging level
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    # Check dependencies
    if args.check_deps:
        check_dependencies()
        return

    if not check_dependencies():
        sys.exit(1)

    # Validate arguments
    if not args.input and not args.directory:
        parser.error("Please specify input file or use -d for directory")
    if args.max_size and args.method == 'pypdf':
        parser.error("--max-size needs the PyMuPDF method; drop -m pypdf")

    # Initialize compressor
    compressor = PDFCompressor()

    try:
        if args.directory or (args.input and os.path.isdir(args.input)):
            # Batch processing
            input_dir = args.directory or args.input
            output_dir = args.output or f"{input_dir}_compressed"

            logger.info(f"Batch compressing PDFs from: {input_dir}")
            logger.info(f"Output directory: {output_dir}")

            results = compressor.batch_compress(
                input_dir, output_dir,
                args.level, args.method, args.max_size
            )

            # Exit with error code if any files failed
            if not all(results.values()):
                sys.exit(1)

        else:
            # Single file processing
            input_file = args.input

            if args.output:
                output_file = args.output
            else:
                # Generate output filename
                input_path = Path(input_file)
                output_file = str(input_path.parent / f"compressed_{input_path.name}")

            logger.info(f"Compressing: {input_file}")
            logger.info(f"Output: {output_file}")

            success = compressor.compress_pdf(
                input_file, output_file,
                args.level, args.method, args.max_size
            )

            if not success:
                logger.error("Compression failed")
                sys.exit(1)

            logger.info("Compression completed successfully!")

    except KeyboardInterrupt:
        logger.info("Compression cancelled by user")
        sys.exit(1)
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
