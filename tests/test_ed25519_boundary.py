"""Direct tests for the Ed25519 verification boundary."""

import pytest

from src.crypto_boundary import (
    probe_backends,
    verify_ed25519,
    verify_pure,
)

RFC8032_T1_PUBLIC = bytes.fromhex(
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
)
RFC8032_T1_SIGNATURE = bytes.fromhex(
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
)


def test_rfc8032_vector_1_accepts():
    assert verify_pure(RFC8032_T1_PUBLIC, RFC8032_T1_SIGNATURE, b"")


def test_router_agrees_with_pure_on_positive_vector():
    assert verify_ed25519(
        RFC8032_T1_PUBLIC, RFC8032_T1_SIGNATURE, b""
    ) == verify_pure(RFC8032_T1_PUBLIC, RFC8032_T1_SIGNATURE, b"")


def test_tampered_signature_rejected():
    bad = bytearray(RFC8032_T1_SIGNATURE)
    bad[0] ^= 1
    assert not verify_pure(RFC8032_T1_PUBLIC, bytes(bad), b"")


def test_tampered_message_rejected():
    assert not verify_pure(RFC8032_T1_PUBLIC, RFC8032_T1_SIGNATURE, b"x")


def test_noncanonical_high_scalar_rejected():
    bad = bytearray(RFC8032_T1_SIGNATURE)
    bad[63] = 0xFF
    assert not verify_pure(RFC8032_T1_PUBLIC, bytes(bad), b"")


def test_noncanonical_y_rejected():
    # y == p is not < p: the only true non-canonical encoding
    bad_pk = (2 ** 255 - 19).to_bytes(32, "little")
    assert not verify_pure(bad_pk, RFC8032_T1_SIGNATURE, b"")


@pytest.mark.parametrize(
    "pk_len,sig_len,msg_len",
    [(31, 64, 0), (32, 63, 0), (0, 64, 1)],
)
def test_wrong_lengths_rejected(pk_len, sig_len, msg_len):
    assert not verify_pure(b"\x00" * pk_len, b"\x00" * sig_len, b"\x00" * msg_len)


def test_parity_with_host_cryptography_lib():
    cryptography = pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PublicKey,
    )

    pk = Ed25519PublicKey.from_public_bytes(RFC8032_T1_PUBLIC)
    pk.verify(RFC8032_T1_SIGNATURE, b"")
    tampered = bytearray(RFC8032_T1_SIGNATURE)
    tampered[0] ^= 1
    with pytest.raises(cryptography.exceptions.InvalidSignature):
        pk.verify(bytes(tampered), b"")
    assert verify_pure(RFC8032_T1_PUBLIC, bytes(tampered), b"") is False


def test_probe_backends_lists_fallback_last():
    backends = probe_backends()
    assert backends[-1] == "pure-python-rfc8032"
