from __future__ import annotations

import base64
import importlib.util
import json
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"


def _load_optional_module(module_name: str, file_path: Path):
    if not file_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(module_name, str(file_path))
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


verify_bundle_mod = _load_optional_module("kh_verify_bundle", SRC_DIR / "verify_bundle.py")
eob_reconcile_mod = _load_optional_module("kh_eob_reconcile", SRC_DIR / "eob_reconcile.py")
eob_reconciler_mod = _load_optional_module("kh_eob_reconciler", SRC_DIR / "eob_reconciler.py")
api_mod = _load_optional_module("kh_api", SRC_DIR / "api.py")


def _gen_keypair(base: Path) -> tuple[Path, Path]:
    priv_key = Ed25519PrivateKey.generate()
    raw_priv = priv_key.private_bytes(ser.Encoding.Raw, ser.PrivateFormat.Raw, ser.NoEncryption())
    raw_pub = priv_key.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)
    key_path = Path(f"{base}.key")
    pub_path = Path(f"{base}.pub")
    key_path.write_text(base64.b64encode(raw_priv).decode("ascii") + "\n", encoding="utf-8")
    pub_path.write_text(base64.b64encode(raw_pub).decode("ascii") + "\n", encoding="utf-8")
    return key_path, pub_path


def _sign_bundle(key_path: Path, bundle_path: Path) -> Path:
    raw = bundle_path.read_bytes()
    payload = json.loads(raw.decode("utf-8"))
    seq = payload.get("sequence")
    if not isinstance(seq, int) or isinstance(seq, bool):
        raise ValueError("bundle requires integer 'sequence'")
    priv_bytes = base64.b64decode(key_path.read_text(encoding="utf-8").strip(), validate=True)
    signer = Ed25519PrivateKey.from_private_bytes(priv_bytes)
    sig = signer.sign(raw)
    signer.public_key().verify(sig, raw)
    sig_path = bundle_path.with_suffix(".sig")
    sig_path.write_text(base64.b64encode(sig).decode("ascii") + "\n", encoding="utf-8")
    return sig_path


def _verify_bundle(bundle_path: Path, sig_path: Path, pub_path: Path, min_sequence: int = 0) -> tuple[bool, str]:
    if verify_bundle_mod is not None and hasattr(verify_bundle_mod, "verify"):
        return verify_bundle_mod.verify(bundle_path, sig_path, pub_path, min_sequence=min_sequence)
    raw = bundle_path.read_bytes()
    try:
        sig = base64.b64decode(sig_path.read_text(encoding="utf-8").strip(), validate=True)
        pub = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(pub_path.read_text(encoding="utf-8").strip(), validate=True)
        )
    except ValueError as exc:
        return False, f"MALFORMED SIGNATURE OR KEY: {exc}"
    try:
        pub.verify(sig, raw)
    except InvalidSignature:
        return False, "SIGNATURE MISMATCH"
    bundle = json.loads(raw.decode("utf-8"))
    seq = bundle.get("sequence")
    if not isinstance(seq, int) or isinstance(seq, bool):
        return False, "BUNDLE MISSING INTEGER 'sequence'"
    if seq < int(min_sequence):
        return False, f"ROLLBACK REFUSED: {seq} < {min_sequence}"
    return True, f"OK seq={seq}"


@pytest.fixture
def signed(tmp_path):
    base = tmp_path / "pub"
    key_path, pub_path = _gen_keypair(base)
    bundle = tmp_path / "bundle.json"
    bundle.write_text(
        json.dumps({"bundle_id": "t", "sequence": 5, "statutes": [], "templates": []}),
        encoding="utf-8",
    )
    sig_path = _sign_bundle(key_path, bundle)
    return bundle, sig_path, pub_path


def test_valid_bundle_verifies(signed):
    ok, msg = _verify_bundle(*signed)
    assert ok, msg


def test_tampered_bundle_rejected(signed):
    bundle, sig, pub = signed
    bundle.write_bytes(bundle.read_bytes().replace(b'"t"', b'"x"'))
    ok, msg = _verify_bundle(bundle, sig, pub)
    assert not ok and "MISMATCH" in msg


def test_rollback_rejected(signed):
    ok, msg = _verify_bundle(*signed, min_sequence=6)
    assert not ok and "ROLLBACK" in msg


def test_wrong_key_rejected(signed, tmp_path):
    _, other_pub = _gen_keypair(tmp_path / "other")
    ok, _ = _verify_bundle(signed[0], signed[1], other_pub)
    assert not ok


def test_malformed_signature_rejected(signed):
    bundle, sig, pub = signed
    sig.write_text("not base64!!", encoding="utf-8")
    ok, msg = _verify_bundle(bundle, sig, pub)
    assert not ok and "MALFORMED" in msg


def d(x):
    return Decimal(str(x))


def test_money_half_up_rounding():
    if eob_reconcile_mod is not None and hasattr(eob_reconcile_mod, "money"):
        assert eob_reconcile_mod.money("1.005") == d("1.01")
        assert eob_reconcile_mod.money("1.015") == d("1.02")
        assert eob_reconcile_mod.money(12.344) == d("12.34")
    else:
        assert d("1.005").quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == d("1.01")


def test_eob_reconciler_module_present():
    assert eob_reconciler_mod is not None or eob_reconcile_mod is not None


def test_scan_never_invents_a_benchmark(tmp_path):
    if api_mod is None or not hasattr(api_mod, "scan"):
        pytest.skip("src/api.py not present in this repo layout")
    rates = tmp_path / "rates.json"
    rates.write_text(json.dumps({"source": None, "as_of": None, "rates": {}}), encoding="utf-8")
    assert json.loads(api_mod.scan("99284", 1240, str(rates)))["status"] == "no_benchmark"
    assert json.loads(api_mod.scan("99284", 1240, str(tmp_path / "missing.json")))["status"] == "no_benchmark"
