from __future__ import annotations

import importlib.util
import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock


def _load_src_module():
    src_path = Path(__file__).resolve().parent.parent / "src" / "generate_advocacy_letter.py"
    spec = importlib.util.spec_from_file_location("pa_health_src_generate_advocacy_letter", str(src_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load module spec from {src_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


src_mod = _load_src_module()


class TestGenerateAdvocacyLetter(unittest.TestCase):
    def test_parse_details_valid_and_invalid(self) -> None:
        parsed = src_mod.parse_details(["claim_id=CLM-100", "cpt=99285"])
        self.assertEqual(parsed, {"claim_id": "CLM-100", "cpt": "99285"})
        with self.assertRaises(ValueError):
            src_mod.parse_details(["missing_equals"])
        with self.assertRaises(ValueError):
            src_mod.parse_details(["   =blank_key"])

    def test_dynamic_utc_date_and_explicit_date_validation(self) -> None:
        buf = io.StringIO()
        with mock.patch.object(src_mod, "utc_today_str", side_effect=["2026-12-01", "2026-12-02"]):
            with redirect_stdout(buf):
                rc1 = src_mod.main(["--recipient", "PID", "--subject", "NSA Review"])
            with redirect_stdout(buf):
                rc2 = src_mod.main(["--recipient", "PID", "--subject", "NSA Review"])
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        rendered = buf.getvalue()
        self.assertIn("Date: 2026-12-01", rendered)
        self.assertIn("Date: 2026-12-02", rendered)

        with self.assertRaises(ValueError):
            src_mod.main(["--recipient", "PID", "--subject", "NSA Review", "--date", "2026-13-45"])


if __name__ == "__main__":
    unittest.main()
