"""Frozen-app entry point: double-clicking the app means `airbridge run`."""

import sys

from airbridge.__main__ import main

if __name__ == "__main__":
    main(sys.argv[1:] or ["run"])
