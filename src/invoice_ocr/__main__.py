"""Module entry point for ``python -m invoice_ocr``."""

import sys

from invoice_ocr.cli import main

if __name__ == "__main__":
    sys.exit(main())
