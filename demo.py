#!/usr/bin/env python3
"""
Demo script for PDF Compressor

This script demonstrates how to use the PDF compression tool
both via command line and programmatically. It also creates
a sample PDF for testing purposes.
"""

import os
import sys

# Add current directory to path to import our compressor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from pdf_compressor import PDFCompressor
    import fitz  # PyMuPDF for creating test PDF
    from PIL import Image, ImageDraw
    import io
except ImportError as e:
    print(f"Error importing libraries: {e}")
    print("Please install dependencies: pip install PyMuPDF pypdf Pillow")
    sys.exit(1)


def create_sample_pdf_with_images(output_path: str, num_pages: int = 3):
    """
    Create a sample PDF with synthetic scanned images for testing.

    Args:
        output_path: Path where to save the sample PDF
        num_pages: Number of pages to create
    """
    print(f"Creating sample PDF with {num_pages} pages...")

    # Create a new PDF document
    doc = fitz.open()

    for page_num in range(num_pages):
        # Create a high-resolution image (simulating a scan)
        img_width, img_height = 2480, 3508  # A4 at 300 DPI

        # Create a PIL image with some content
        img = Image.new('RGB', (img_width, img_height), color='white')
        draw = ImageDraw.Draw(img)

        # Add some content to simulate a scanned document
        # Draw some text-like rectangles (simulating text blocks)
        for i in range(20):
            y = 200 + i * 60
            # Title or paragraph
            if i == 0:
                draw.rectangle([200, y, 2000, y + 40], fill='black')
            else:
                # Simulate text lines
                for j in range(5):
                    x = 200 + j * 400
                    width = 300 if j < 4 else 200  # Last line shorter
                    if x + width < img_width - 200:
                        draw.rectangle([x, y, x + width, y + 20], fill='gray')

        # Add some "image" content (colored rectangles)
        if page_num == 1:  # Add an image on page 2
            draw.rectangle([400, 1500, 1400, 2200], fill='lightblue', outline='blue', width=5)
            draw.rectangle([600, 1700, 1200, 2000], fill='red')

        # Add page number
        draw.rectangle([2000, 3300, 2300, 3350], fill='black')

        # Convert PIL image to bytes
        img_bytes = io.BytesIO()
        img.save(img_bytes, format='JPEG', quality=95, dpi=(300, 300))
        img_bytes = img_bytes.getvalue()

        # Create a new page in the PDF
        page = doc.new_page(width=595, height=842)  # A4 size in points

        # Insert the image
        page.insert_image(page.rect, stream=img_bytes)

    # Save the document
    doc.save(output_path)
    doc.close()

    file_size = os.path.getsize(output_path)
    print(f"✓ Created sample PDF: {output_path}")
    print(f"  Size: {file_size / (1024*1024):.1f} MB")

    return output_path


def demo_programmatic_usage():
    """Demonstrate using the PDF compressor programmatically."""
    print("\n" + "="*60)
    print("PROGRAMMATIC USAGE DEMO")
    print("="*60)

    # Create sample PDF
    sample_pdf = "sample_scanned_document.pdf"
    create_sample_pdf_with_images(sample_pdf, num_pages=3)

    # Initialize compressor
    compressor = PDFCompressor()

    # Test different compression levels
    levels = ['low', 'medium', 'high']

    print(f"\nTesting compression levels on {sample_pdf}:")
    print("-" * 50)

    original_size = compressor.get_file_size(sample_pdf)

    for level in levels:
        output_file = f"compressed_{level}_{sample_pdf}"

        print(f"\n🔄 Compressing with '{level}' level...")

        success = compressor.compress_pdf(
            input_path=sample_pdf,
            output_path=output_file,
            compression_level=level,
            method='pymupdf'  # Use PyMuPDF for best results
        )

        if success:
            compressed_size = compressor.get_file_size(output_file)
            ratio = ((original_size - compressed_size) / original_size) * 100

            print(f"✓ Success!")
            print(f"  Original: {compressor.format_file_size(original_size)}")
            print(f"  Compressed: {compressor.format_file_size(compressed_size)}")
            print(f"  Saved: {compressor.format_file_size(original_size - compressed_size)} ({ratio:.1f}%)")
        else:
            print(f"✗ Failed to compress with {level} level")


def demo_batch_processing():
    """Demonstrate batch processing capabilities."""
    print("\n" + "="*60)
    print("BATCH PROCESSING DEMO")
    print("="*60)

    # Create a test directory with multiple PDFs
    test_dir = "test_pdfs"
    output_dir = "compressed_pdfs"

    os.makedirs(test_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    # Create multiple sample PDFs
    sample_files = []
    for i in range(3):
        filename = f"sample_document_{i+1}.pdf"
        filepath = os.path.join(test_dir, filename)
        create_sample_pdf_with_images(filepath, num_pages=2)
        sample_files.append(filepath)

    # Initialize compressor
    compressor = PDFCompressor()

    print(f"\n🔄 Batch compressing {len(sample_files)} PDFs...")
    print(f"Input directory: {test_dir}")
    print(f"Output directory: {output_dir}")

    # Perform batch compression
    results = compressor.batch_compress(
        input_dir=test_dir,
        output_dir=output_dir,
        compression_level='medium',
        method='auto'
    )

    print(f"\n📊 Batch Results:")
    for filename, success in results.items():
        status = "✓ Success" if success else "✗ Failed"
        print(f"  {filename}: {status}")


def demo_command_line_usage():
    """Demonstrate command line usage examples."""
    print("\n" + "="*60)
    print("COMMAND LINE USAGE EXAMPLES")
    print("="*60)

    print("Here are some command line examples you can try:")
    print()

    examples = [
        ("Basic compression:", "python3 pdf_compressor.py sample_scanned_document.pdf"),
        ("High compression:", "python3 pdf_compressor.py sample_scanned_document.pdf -l high -o tiny_document.pdf"),
        ("Verbose output:", "python3 pdf_compressor.py sample_scanned_document.pdf -v"),
        ("Force pypdf method:", "python3 pdf_compressor.py sample_scanned_document.pdf -m pypdf"),
        ("Batch compress:", "python3 pdf_compressor.py -d test_pdfs -o compressed_pdfs -l medium"),
    ]

    for description, command in examples:
        print(f"🔸 {description}")
        print(f"   {command}")
        print()


def cleanup_demo_files():
    """Clean up files created during the demo."""
    print("\n" + "="*60)
    print("CLEANUP")
    print("="*60)

    # Files and directories to clean up
    cleanup_items = [
        "sample_scanned_document.pdf",
        "compressed_low_sample_scanned_document.pdf",
        "compressed_medium_sample_scanned_document.pdf",
        "compressed_high_sample_scanned_document.pdf",
        "test_pdfs",
        "compressed_pdfs"
    ]

    print("Cleaning up demo files...")

    for item in cleanup_items:
        if os.path.isfile(item):
            os.remove(item)
            print(f"🗑️  Removed file: {item}")
        elif os.path.isdir(item):
            import shutil
            shutil.rmtree(item)
            print(f"🗑️  Removed directory: {item}")

    print("✓ Cleanup complete!")


def main():
    """Main demo function."""
    print("🔷 PDF Compressor Demo")
    print("=" * 60)
    print("This demo will show you how to use the PDF compression tool")
    print("for scanned documents. It will create sample PDFs and compress them.")
    print()

    try:
        # Run demos
        demo_programmatic_usage()
        demo_batch_processing()
        demo_command_line_usage()

        print("\n" + "="*60)
        print("✅ DEMO COMPLETE!")
        print("="*60)
        print("The PDF compressor is working correctly!")
        print("You can now use it on your own scanned PDFs.")
        print()
        print("To compress your own PDFs:")
        print("  python3 pdf_compressor.py your_file.pdf")
        print()
        print("For help:")
        print("  python3 pdf_compressor.py --help")

        # Ask if user wants to clean up
        print("\n" + "-"*60)
        cleanup = input("Clean up demo files? (y/N): ").strip().lower()
        if cleanup in ['y', 'yes']:
            cleanup_demo_files()
        else:
            print("Demo files kept for your inspection.")

    except Exception as e:
        print(f"\n❌ Demo failed: {str(e)}")
        print("Please check that all dependencies are installed:")
        print("  pip install PyMuPDF pypdf Pillow")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
