package org.keystonehealth.vault

import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer

/**
 * Single-path Ed25519 verify via BouncyCastle's lightweight API: no JCA
 * provider lookup, no reflection, same behaviour on every API level.
 * Fails closed.
 */
object Ed25519Verifier {
    @JvmStatic
    fun verify(
        publicKeyRaw: ByteArray,
        signature: ByteArray,
        message: ByteArray
    ): Boolean {
        if (publicKeyRaw.size != 32 || signature.size != 64) return false
        return try {
            val signer = Ed25519Signer()
            signer.init(false, Ed25519PublicKeyParameters(publicKeyRaw, 0))
            signer.update(message, 0, message.size)
            signer.verifySignature(signature)
        } catch (e: Exception) {
            false
        }
    }
}
