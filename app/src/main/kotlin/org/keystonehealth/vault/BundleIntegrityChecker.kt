package org.keystonehealth.vault

import java.security.MessageDigest

/**
 * Hash-only bundle cross-checker.
 * Cryptographic signature verification is handled exclusively by Ed25519Verifier;
 * this checker compares computed SHA-256 digests against expected hex digests.
 */
object BundleIntegrityChecker {
    fun sha256Hex(payload: ByteArray): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(payload)
        val out = CharArray(digest.size * 2)
        val hexDigits = "0123456789abcdef"
        for (i in digest.indices) {
            val v = digest[i].toInt() and 0xff
            out[i * 2] = hexDigits[v ushr 4]
            out[i * 2 + 1] = hexDigits[v and 0x0f]
        }
        return String(out)
    }

    fun verifyHashOnly(payload: ByteArray, expectedSha256Hex: String): Boolean {
        val normalizedExpected = expectedSha256Hex.trim().lowercase()
        if (normalizedExpected.length != 64) {
            return false
        }
        val actualHex = sha256Hex(payload)
        return MessageDigest.isEqual(
            actualHex.toByteArray(Charsets.US_ASCII),
            normalizedExpected.toByteArray(Charsets.US_ASCII)
        )
    }

    fun verifyEntries(entries: Map<ByteArray, String>): Boolean {
        for ((payload, expectedHex) in entries) {
            if (!verifyHashOnly(payload, expectedHex)) {
                return false
            }
        }
        return true
    }
}
