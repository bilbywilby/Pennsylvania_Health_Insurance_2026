package org.keystonehealth.vault

object PythonBridge {
    data class BridgeVector(
        val name: String,
        val publicKeySpki: ByteArray,
        val message: ByteArray,
        val signature: ByteArray,
        val expectedSha256Hex: String,
        val expectedValid: Boolean
    )

    data class VerificationResult(
        val name: String,
        val signatureValid: Boolean,
        val hashMatched: Boolean,
        val passed: Boolean
    )

    fun healthCheckPayload(): Map<String, String> = mapOf(
        "bridge" to "PythonBridge",
        "status" to "ready"
    )

    fun evaluateVector(vector: BridgeVector, sdkInt: Int): VerificationResult {
        val sigOk = Ed25519Verifier.verify(
            publicKeyDerSpki = vector.publicKeySpki,
            message = vector.message,
            signature = vector.signature,
            sdkInt = sdkInt
        )
        val hashOk = BundleIntegrityChecker.verifyHashOnly(
            payload = vector.message,
            expectedSha256Hex = vector.expectedSha256Hex
        )
        val passed = (sigOk == vector.expectedValid) && hashOk
        return VerificationResult(
            name = vector.name,
            signatureValid = sigOk,
            hashMatched = hashOk,
            passed = passed
        )
    }

    fun evaluateAll(vectors: List<BridgeVector>, sdkInt: Int): List<VerificationResult> =
        vectors.map { evaluateVector(it, sdkInt) }
}
