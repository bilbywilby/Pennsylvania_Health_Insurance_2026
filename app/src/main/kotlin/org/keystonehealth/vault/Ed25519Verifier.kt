package org.keystonehealth.vault

import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import org.bouncycastle.jce.provider.BouncyCastleProvider

object Ed25519Verifier {
    private val x509Prefix = byteArrayOf(
        0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b.toByte(),
        0x65, 0x70, 0x03, 0x21, 0x00
    )

    private val bcProvider by lazy { BouncyCastleProvider() }

    fun verify(
        publicKeyRaw: ByteArray,
        signature: ByteArray,
        message: ByteArray
    ): Boolean {
        if (publicKeyRaw.size != 32 || signature.size != 64) return false
        val spki = x509Prefix + publicKeyRaw
        return try {
            val (sig, kf) = resolveProviders()
            val publicKey = kf.generatePublic(X509EncodedKeySpec(spki))
            sig.initVerify(publicKey)
            sig.update(message)
            sig.verify(signature)
        } catch (e: Exception) {
            false
        }
    }

    private fun resolveProviders(): Pair<Signature, KeyFactory> =
        try {
            Signature.getInstance("Ed25519") to
                KeyFactory.getInstance("Ed25519")
        } catch (e: java.security.NoSuchAlgorithmException) {
            Signature.getInstance("Ed25519", bcProvider) to
                KeyFactory.getInstance("Ed25519", bcProvider)
        }
}
