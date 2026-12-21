"""Run the same isolated preview as main.py --web --demo."""

import sys

from main import main


if __name__ == "__main__":
    main(["--web", "--demo", *sys.argv[1:]])
