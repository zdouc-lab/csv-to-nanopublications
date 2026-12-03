"""CSV -> nanopublications. Run `uv run main.py --help` for the options."""

import sys

from csv2np.cli import main

if __name__ == "__main__":
    sys.exit(main())
