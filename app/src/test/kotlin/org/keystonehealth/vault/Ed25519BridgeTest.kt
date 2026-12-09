package org.keystonehealth.vault

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class Ed25519BridgeTest {
    private fun hexToBytes(hex: String): ByteArray {
        val clean = hex.trim()
        require(clean.length % 2 == 0) { "Hex string must have even length" }
        return ByteArray(clean.length / 2) { idx ->
            clean.substring(idx * 2, idx * 2 + 2).toInt(16).toByte()
        }
    }

    private fun sampleVectors(): List<PythonBridge.BridgeVector> = listOf(
        PythonBridge.BridgeVector(
            name = "rfc8032_tv1_empty",
            publicKeySpki = hexToBytes(
                "302a300506032b6570032100d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
            ),
            message = ByteArray(0),
            signature = hexToBytes(
                "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bb24683723d3652194b51"
            ),
            expectedSha256Hex = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            expectedValid = true
        ),
        PythonBridge.BridgeVector(
            name = "tampered_message_negative",
            publicKeySpki = hexToBytes(
                "302a300506032b65700321003d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"
            ),
            message = hexToBytes("73"),
            signature = hexToBytes(
                "92a009a9f0d4ca93e80da993902dc26b5c80310ff494608938db12b58b7a3bc9e83a4630d327849781b68b94446105785df3a5e71c3402d5669a3d39b9145a02"
            ),
            expectedSha256Hex = "4d34987639a7d6c7d9b6f0c6f3e0c2b3b5a4d1e2f3a4b5c6d7e8f90123456789",
            expectedValid = false
        )
    )

    @Test
    fun verifyApi33StandardProvider() {
        val tv = sampleVectors().first()
        val ok = Ed25519Verifier.verify(tv.publicKeySpki, tv.message, tv.signature, sdkInt = 33)
        assertTrue(ok)
    }

    @Test
    fun verifyApi26To32BouncyCastleFallback() {
        val tv = sampleVectors().first()
        for (apiLevel in listOf(26, 29, 32)) {
            val ok = Ed25519Verifier.verify(tv.publicKeySpki, tv.message, tv.signature, sdkInt = apiLevel)
            assertTrue("Expected SDK $apiLevel fallback to verify", ok)
        }
    }

    @Test
    fun bundleIntegrityCheckerIsHashOnly() {
        val payload = "ledger-chunk-v1".encodeToByteArray()
        val expected = BundleIntegrityChecker.sha256Hex(payload)
        assertTrue(BundleIntegrityChecker.verifyHashOnly(payload, expected))
        assertFalse(BundleIntegrityChecker.verifyHashOnly(payload, "0".repeat(64)))
    }
}
