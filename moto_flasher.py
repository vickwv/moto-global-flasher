#!/usr/bin/env python3
"""Direct script entry point so users can run `python3 moto_flasher.py` without installing."""

import sys
from moto_flasher.cli import main

if __name__ == "__main__":
    sys.exit(main())
