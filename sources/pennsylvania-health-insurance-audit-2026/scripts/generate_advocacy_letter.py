#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_MOD_NAME = "pa_health_advocacy_letter_src"
_SRC_PATH = Path(__file__).resolve().parent.parent / "src" / "generate_advocacy_letter.py"


def _load_src_module():
    existing = sys.modules.get(_MOD_NAME)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(_MOD_NAME, str(_SRC_PATH))
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load module spec from {_SRC_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MOD_NAME] = module
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    mod = _load_src_module()
    return mod.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
