#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

_SRC_FILE = Path(__file__).resolve().parent.parent / "src" / "generate_advocacy_letter.py"
_MOD_NAME = "generate_advocacy_letter"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, _SRC_FILE)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError(f"Unable to load {_SRC_FILE}")
_MOD = sys.modules.get(_MOD_NAME)
if _MOD is None:
    _MOD = importlib.util.module_from_spec(_SPEC)
    sys.modules[_MOD_NAME] = _MOD
_SPEC.loader.exec_module(_MOD)

main = _MOD.main

if __name__ == "__main__":
    raise SystemExit(main())
