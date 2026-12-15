"""Shrink scanned PDFs until they fit under an upload limit, entirely on your own computer."""

from .compressor import PDFCompressor, default_output_path, format_size, main, parse_size

__all__ = ["PDFCompressor", "default_output_path", "format_size", "main", "parse_size"]
