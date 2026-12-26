import sys

from .cli import main

if __name__ == "__main__":  # not when a voice process starts
    sys.exit(main())
