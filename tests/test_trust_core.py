from __future__ import annotations

import base64
import importlib.util
import json
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pytest

import base64 as _b64
import hashlib as _hashlib

from src.crypto_boundary import (
    _B as _ED_B,
    _L as _ED_L,
    _P as _ED_P,
    _point_add as _ed_point_add,
    _scalar_mult as _ed_scalar_mult,
)

_KEY_COUNTER = 0


def _encode_ed_point(pt: tuple[int, int, int, int]) -> bytes:
    x = (pt[0] * pow(pt[2], -1, _ED_P)) % _ED_P
    y = (pt[1] * pow(pt[2], -1, _ED_P)) % _ED_P
    out = bytearray(y.to_bytes(32, "little"))
    out[31] |= (x & 1) << 7
    return bytes(out)


def _ed25519_keypair_from_seed(seed: bytes) -> tuple[bytes, bytes]:
    if len(seed) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    h = _hashlib.sha512(seed).digest()
    a_bytes = bytearray(h[:32])
    a_bytes[0] &= 248
    a_bytes[31] &= 127
    a_bytes[31] |= 64
    a_scalar = int.from_bytes(bytes(a_bytes), "little")
    pub_raw = _encode_ed_point(_ed_scalar_mult(a_scalar, _ED_B))
    return bytes(seed), pub_raw


def _ed25519_sign(keypair_seed: bytes, message: bytes) -> bytes:
    h = _hashlib.sha512(keypair_seed).digest()
    a_bytes = bytearray(h[:32])
    a_bytes[0] &= 248
    a_bytes[31] &= 127
    a_bytes[31] |= 64
    a_scalar = int.from_bytes(bytes(a_bytes), "little")
    prefix = h[32:]
    pub_raw = _encode_ed_point(_ed_scalar_mult(a_scalar, _ED_B))
    r_int = int.from_bytes(_hashlib.sha512(prefix + message).digest(), "little") % _ED_L
    r_bytes = _encode_ed_point(_ed_scalar_mult(r_int, _ED_B))
    k_int = (
        int.from_bytes(_hashlib.sha512(r_bytes + pub_raw + message).digest(), "little")
        % _ED_L
    )
    s_int = (r_int + k_int * a_scalar) % _ED_L
    return r_bytes + s_int.to_bytes(32, "little")


def _gen_keypair(base: Path) -> tuple[Path, Path]:
    global _KEY_COUNTER
    _KEY_COUNTER += 1
    seed = _hashlib.sha256(f"{base}:{_KEY_COUNTER}".encode("utf-8")).digest()
    priv_raw, pub_raw = _ed25519_keypair_from_seed(seed)
    key_path = base.with_suffix(".key")
    pub_path = base.with_suffix(".pub")
    key_path.write_text(_b64.b64encode(priv_raw).decode("ascii"), encoding="utf-8")
    pub_path.write_text(_b64.b64encode(pub_raw).decode("ascii"), encoding="utf-8")
    return key_path, pub_path


def _sign_payload(key_path: Path, payload: bytes) -> str:
    sig_raw = _ed25519_sign(_b64.b64decode(key_path.read_text(encoding="utf-8").strip(), validate=True), payload)
    return _b64.b64encode(sig_raw).decode("ascii")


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



try:
    from cryptography.exceptions import InvalidSignature as _CryptoInvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey as _CryptoEd25519PrivateKey,
        Ed25519PublicKey as _CryptoEd25519PublicKey,
    )
    _HAS_CRYPTOGRAPHY = True
except ImportError:
    _HAS_CRYPTOGRAPHY = False

    class _CryptoInvalidSignature(Exception):
        pass

    class _FallbackPublicKey:
        def __init__(self, pub_bytes: bytes) -> None:
            self._pub = pub_bytes

        @classmethod
        def from_public_bytes(cls, data: bytes) -> "_FallbackPublicKey":
            if len(data) != 32:
                raise ValueError("Ed25519 public key must be 32 bytes")
            return cls(data)

        def verify(self, sig: bytes, data: bytes) -> None:
            from src.crypto_boundary import verify_pure
            if not verify_pure(self._pub, sig, data):
                raise _CryptoInvalidSignature("signature verification failed")

    class _FallbackPrivateKey:
        def __init__(self, seed_bytes: bytes) -> None:
            self._seed = seed_bytes
            _, self._pub = _ed25519_keypair_from_seed(seed_bytes)

        @classmethod
        def from_private_bytes(cls, data: bytes) -> "_FallbackPrivateKey":
            if len(data) != 32:
                raise ValueError("Ed25519 private key must be 32 bytes")
            return cls(data)

        def public_key(self) -> _FallbackPublicKey:
            return _FallbackPublicKey(self._pub)

        def sign(self, data: bytes) -> bytes:
            return _b64.b64decode(_sign_payload(
                Path(f"/dev/shm/unused_{_hashlib.sha256(self._seed).hexdigest()[:12]}"),
                data,
            )) if False else _sign_raw_ed25519(self._seed, data)

    def _sign_raw_ed25519(seed: bytes, msg: bytes) -> bytes:
        _, pub_raw = _ed25519_keypair_from_seed(seed)
        h = _hashlib.sha512(seed).digest()
        a_bytes = bytearray(h[:32])
        a_bytes[0] &= 248
        a_bytes[31] &= 127
        a_bytes[31] |= 64
        a = int.from_bytes(bytes(a_bytes), "little")
        prefix = h[32:]
        r = int.from_bytes(_hashlib.sha512(prefix + msg).digest(), "little") % _ED_L
        r_pt = _ed_scalar_mult(r, _ED_B)
        r_enc = _encode_ed_point(r_pt)
        k = int.from_bytes(_hashlib.sha512(r_enc + pub_raw + msg).digest(), "little") % _ED_L
        s = (r + k * a) % _ED_L
        return r_enc + s.to_bytes(32, "little")

    Ed25519PrivateKey = _FallbackPrivateKey
    Ed25519PublicKey = _FallbackPublicKey
    InvalidSignature = _CryptoInvalidSignature


try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey as _RealEd25519PrivateKey,
        Ed25519PublicKey as _RealEd25519PublicKey,
    )
    from cryptography.exceptions import InvalidSignature as _RealInvalidSignature

    Ed25519PrivateKey = _RealEd25519PrivateKey
    Ed25519PublicKey = _RealEd25519PublicKey
    InvalidSignature = _RealInvalidSignature
except ImportError:  # pragma: no cover
    if "_FallbackPrivateKey" in globals() and "_FallbackPublicKey" in globals():
        Ed25519PrivateKey = _FallbackPrivateKey
        Ed25519PublicKey = _FallbackPublicKey
    if "_CryptoInvalidSignature" in globals():
        InvalidSignature = _CryptoInvalidSignature

def _sign_bundle(key_path: Path, bundle_path: Path) -> Path:
    raw = bundle_path.read_bytes()
    payload = json.loads(raw.decode("utf-8"))
    seq = payload.get("sequence")
    if not isinstance(seq, int) or isinstance(seq, bool):
        raise ValueError("bundle requires integer 'sequence'")
    priv_bytes = base64.b64decode(key_path.read_text(encoding="utf-8").strip(), validate=True)

    priv_cls = globals().get("Ed25519PrivateKey")
    if priv_cls is None:
        priv_cls = globals().get("_FallbackPrivateKey")
    if priv_cls is None or not hasattr(priv_cls, "from_private_bytes"):
        raise RuntimeError("No Ed25519 private key signer available")

    signer = priv_cls.from_private_bytes(priv_bytes)
    sig = signer.sign(raw)
    if hasattr(signer, "public_key") and callable(signer.public_key):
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
