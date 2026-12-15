"""Shrink scanned PDFs until they fit under an upload limit, entirely on your own computer."""

from .compressor import PDFCompressor, check_dependencies, default_output_path, main, parse_size

__all__ = ["PDFCompressor", "check_dependencies", "default_output_path", "main", "parse_size"]
