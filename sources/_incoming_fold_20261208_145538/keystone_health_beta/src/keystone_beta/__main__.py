"""Zipapp / python -m entry point."""
import sys

from keystone_beta.cli import main

if __name__ == "__main__":
    try:
        rc = main()
    except SystemExit as e:
        sys.exit(e.code or 0)
    else:
        if rc is None:
            sys.exit(0)
        elif isinstance(rc, int):
            sys.exit(rc)
        else:
            sys.exit(1)
