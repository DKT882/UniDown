"""Entry point for `python -m universal_downloader`."""

import sys

from universal_downloader.app import run_gui


def main() -> int:
    return run_gui(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())

