"""Ed25519 verification boundary: Kotlin/JCA bridge first, pure-Python RFC 8032 fallback."""

from __future__ import annotations

import hashlib

_JAVA_CLASS = "org.keystonehealth.vault.Ed25519Verifier"
_BRIDGE_UNSET = object()
_bridge_cache: list[object] = [_BRIDGE_UNSET]

_P = (1 << 255) - 19
_L = (1 << 252) + 27742317777372353535851937790883648493
_MASK = (1 << 255) - 1
_D = (-121665 * pow(121666, -1, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _java_bridge():
    if _bridge_cache[0] is _BRIDGE_UNSET:
        try:
            from java import jclass  # type: ignore[import-not-found]

            _bridge_cache[0] = jclass(_JAVA_CLASS)
        except Exception:
            _bridge_cache[0] = None
    return _bridge_cache[0]


def probe_backends() -> list[str]:
    """Ordered list of verification backends available right now."""
    backends = []
    if _java_bridge() is not None:
        backends.append("kotlin-java.security")
    backends.append("pure-python-rfc8032")
    return backends


def _recover_x(y: int, sign: int):
    """Recover the x coordinate of a point, or None if invalid."""
    if y >= _P:
        return None
    u = (y * y - 1) % _P
    v = (_D * y * y + 1) % _P
    if v == 0:
        return None
    x = pow(u * pow(v, -1, _P), (_P + 3) // 8, _P)
    check = (v * x * x) % _P
    if check == _P - u:
        x = (x * _I) % _P
    elif check != u:
        return None
    if x == 0 and sign:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


def _base_point():
    by = (4 * pow(5, -1, _P)) % _P
    bx = _recover_x(by, 0)
    if bx is None:
        raise RuntimeError("ed25519 base point derivation failed")
    return (bx, by, 1, (bx * by) % _P)


_B = _base_point()


def _point_add(p1, p2):
    """RFC 8032 section 5.1.4 addition, extended coordinates."""
    a_ = ((p1[1] - p1[0]) * (p2[1] - p2[0])) % _P
    b_ = ((p1[1] + p1[0]) * (p2[1] + p2[0])) % _P
    c_ = (2 * p1[3] * _D * p2[3]) % _P
    d_ = (2 * p1[2] * p2[2]) % _P
    e_, f_ = b_ - a_, d_ - c_
    g_, h_ = d_ + c_, b_ + a_
    return (
        (e_ * f_) % _P,
        (g_ * h_) % _P,
        (f_ * g_) % _P,
        (e_ * h_) % _P,
    )


def _scalar_mult(k: int, point):
    q = (0, 1, 1, 0)
    while k:
        if k & 1:
            q = _point_add(q, point)
        point = _point_add(point, point)
        k >>= 1
    return q


def _point_equal(p1, p2) -> bool:
    return (
        (p1[0] * p2[2]) % _P == (p2[0] * p1[2]) % _P
        and (p1[1] * p2[2]) % _P == (p2[1] * p1[2]) % _P
    )


def _decode_point(encoded):
    """Decode 32 bytes -> (X, Y, 1, X*Y), or None if not canonical."""
    value = int.from_bytes(encoded, "little")
    sign = value >> 255
    y = value & _MASK
    x = _recover_x(y, sign)
    if x is None:
        return None
    if (y | (sign << 255)) != value:
        return None
    return (x, y, 1, (x * y) % _P)


def verify_pure(public_key, signature, message) -> bool:
    """Pure-Python RFC 8032 Ed25519 verification."""
    if len(public_key) != 32 or len(signature) != 64:
        return False
    a_pt = _decode_point(public_key)
    r_pt = _decode_point(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if a_pt is None or r_pt is None or s >= _L:
        return False
    k = int.from_bytes(
        hashlib.sha512(signature[:32] + public_key + message).digest(),
        "little",
    ) % _L
    lhs = _scalar_mult(s, _B)
    rhs = _point_add(r_pt, _scalar_mult(k, a_pt))
    return _point_equal(lhs, rhs)


def verify_ed25519(public_key, signature, message) -> bool:
    """Authoritative verify: Kotlin bridge first, pure-Python fallback."""
    bridge = _java_bridge()
    if bridge is not None:
        try:
            return bool(
                bridge.verify(
                    bytes(public_key),
                    bytes(signature),
                    bytes(message),
                )
            )
        except Exception:
            pass
    return verify_pure(public_key, signature, message)
