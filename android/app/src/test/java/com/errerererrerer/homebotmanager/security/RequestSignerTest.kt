package com.errerererrerer.homebotmanager.security

import java.io.File
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.PublicKey
import java.security.SecureRandom
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.security.spec.X509EncodedKeySpec
import java.util.Base64
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

private val fixture = Json.parseToJsonElement(
    File("../../tests/fixtures/signing_vectors.json").readText()
).jsonObject

private fun loadPublicKey(): PublicKey {
    val encoded = fixture.getValue("public_key_b64").jsonPrimitive.content
    val spec = X509EncodedKeySpec(Base64.getDecoder().decode(encoded))
    return KeyFactory.getInstance("EC").generatePublic(spec)
}

private fun generateKeyPair() = KeyPairGenerator.getInstance("EC").run {
    initialize(ECGenParameterSpec("secp256r1"))
    generateKeyPair()
}

private fun verifies(publicKey: PublicKey, canonical: ByteArray, signature: ByteArray): Boolean {
    val verifier = Signature.getInstance("SHA256withECDSA")
    verifier.initVerify(publicKey)
    verifier.update(canonical)
    return verifier.verify(signature)
}

class RequestSignerTest {
    @Test
    fun sharedVectorsMatchCanonicalRequest() {
        val vectors = fixture.getValue("vectors").jsonArray.map { it.jsonObject }
        assertEquals(
            setOf("empty_body", "utf8_body"),
            vectors.map { it.getValue("name").jsonPrimitive.content }.toSet()
        )

        val publicKey = loadPublicKey()
        vectors.forEach { vector ->
            val body = vector.getValue("body").jsonPrimitive.content.toByteArray(Charsets.UTF_8)
            val canonical = canonicalRequest(
                vector.getValue("method").jsonPrimitive.content,
                vector.getValue("path").jsonPrimitive.content,
                vector.getValue("timestamp").jsonPrimitive.content.toLong(),
                vector.getValue("nonce").jsonPrimitive.content,
                body
            )
            val lines = String(canonical, Charsets.UTF_8).split('\n')
            assertEquals(5, lines.size)
            assertEquals(vector.getValue("body_sha256").jsonPrimitive.content, lines[4])

            val verifier = Signature.getInstance("SHA256withECDSA")
            verifier.initVerify(publicKey)
            verifier.update(canonical)
            val signature = Base64.getDecoder().decode(
                vector.getValue("signature_b64").jsonPrimitive.content
            )
            assertTrue(verifier.verify(signature))
        }
    }

    @Test
    fun methodCaseDoesNotChangeCanonicalText() {
        val lower = canonicalRequest(
            "post", "/v1/status?full=1", 1700000000L, "0123456789abcdef", ByteArray(0)
        )
        val upper = canonicalRequest(
            "POST", "/v1/status?full=1", 1700000000L, "0123456789abcdef", ByteArray(0)
        )

        assertEquals(String(upper, Charsets.UTF_8), String(lower, Charsets.UTF_8))
    }

    @Test
    fun keyRolesUseServerWireNames() {
        assertEquals("device", KeyRole.DEVICE.wireName)
        assertEquals("approval", KeyRole.APPROVAL.wireName)
    }

    @Test
    fun headersContainExactValuesAndVerifiableSignature() {
        val keyPair = generateKeyPair()
        val body = "Request body".toByteArray(Charsets.UTF_8)
        val path = "/v1/chat/bot-planner?mode=raw"
        var clockCalls = 0
        var nonceCalls = 0
        val signer = RequestSigner(
            "device-123",
            {
                clockCalls += 1
                1700000060L
            },
            {
                nonceCalls += 1
                "ABCDEFGHIJKLMNOP_1234-"
            }
        )
        val signature = Signature.getInstance("SHA256withECDSA")
        signature.initSign(keyPair.private)

        val headers = signer.headers(KeyRole.DEVICE, signature, "post", path, body)

        assertEquals(5, headers.size)
        assertEquals(
            setOf(
                "X-HomeBotManager-Device",
                "X-HomeBotManager-Key",
                "X-HomeBotManager-Time",
                "X-HomeBotManager-Nonce",
                "X-HomeBotManager-Signature"
            ),
            headers.keys
        )
        assertEquals("device-123", headers.getValue("X-HomeBotManager-Device"))
        assertEquals("device", headers.getValue("X-HomeBotManager-Key"))
        assertEquals("1700000060", headers.getValue("X-HomeBotManager-Time"))
        assertEquals("ABCDEFGHIJKLMNOP_1234-", headers.getValue("X-HomeBotManager-Nonce"))
        assertEquals(1, clockCalls)
        assertEquals(1, nonceCalls)

        val signatureBytes = Base64.getDecoder().decode(
            headers.getValue("X-HomeBotManager-Signature")
        )
        val canonical = canonicalRequest(
            "POST", path, 1700000060L, "ABCDEFGHIJKLMNOP_1234-", body
        )
        assertTrue(verifies(keyPair.public, canonical, signatureBytes))
    }

    @Test
    fun changingOneBodyByteInvalidatesSignature() {
        val keyPair = generateKeyPair()
        val path = "/v1/chat/bot-planner"
        val originalBody = "abc".toByteArray(Charsets.UTF_8)
        val changedBody = "xbc".toByteArray(Charsets.UTF_8)
        val signer = RequestSigner(
            "device-123",
            { 1700000000L },
            { "0123456789abcdef" }
        )
        val signature = Signature.getInstance("SHA256withECDSA")
        signature.initSign(keyPair.private)
        val headers = signer.headers(KeyRole.DEVICE, signature, "POST", path, originalBody)
        val signatureBytes = Base64.getDecoder().decode(
            headers.getValue("X-HomeBotManager-Signature")
        )

        val original = canonicalRequest(
            "POST", path, 1700000000L, "0123456789abcdef", originalBody
        )
        val changed = canonicalRequest(
            "POST", path, 1700000000L, "0123456789abcdef", changedBody
        )
        assertTrue(verifies(keyPair.public, original, signatureBytes))
        assertFalse(verifies(keyPair.public, changed, signatureBytes))
    }

    @Test
    fun newNonceUses32LowercaseHexCharactersAndChanges() {
        val random = SecureRandom()
        val first = newNonce(random)
        val second = newNonce(random)

        assertEquals(32, first.length)
        assertEquals(32, second.length)
        assertTrue(first.matches(Regex("[0-9a-f]{32}")))
        assertTrue(second.matches(Regex("[0-9a-f]{32}")))
        assertNotEquals(first, second)
    }
}
