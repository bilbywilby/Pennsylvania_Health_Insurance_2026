"""Chaquopy bridge probe for the Keystone Health engine."""


def health_check():
    backends = []
    try:
        from src.crypto_boundary import probe_backends
        backends = probe_backends()
    except Exception:
        backends = ["pending-engine-cutover"]
    return {
        "status": "ok",
        "engine": "keystone_health",
        "runtime": "stdlib-only",
        "ed25519_backends": backends,
    }
