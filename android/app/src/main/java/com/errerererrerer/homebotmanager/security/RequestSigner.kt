package com.errerererrerer.homebotmanager.security

import java.security.MessageDigest
import java.security.SecureRandom
import java.security.Signature
import java.util.Base64
import java.util.Locale

private fun ByteArray.toHex(): String = joinToString("") { byte ->
    String.format(Locale.ROOT, "%02x", byte.toInt() and 0xff)
}

fun canonicalRequest(
    method: String,
    path: String,
    timestamp: Long,
    nonce: String,
    body: ByteArray
): ByteArray {
    val bodyHash = MessageDigest.getInstance("SHA-256").digest(body).toHex()
    val canonical = listOf(
        method.uppercase(),
        path,
        timestamp.toString(),
        nonce,
        bodyHash
    ).joinToString("\n")
    return canonical.toByteArray(Charsets.UTF_8)
}

enum class KeyRole(val wireName: String) {
    DEVICE("device"),
    APPROVAL("approval")
}

fun newNonce(random: SecureRandom = SecureRandom()): String {
    val bytes = ByteArray(16)
    random.nextBytes(bytes)
    return bytes.toHex()
}

class RequestSigner(
    private val deviceId: String,
    private val clock: () -> Long,
    private val nonces: () -> String
) {
    fun headers(
        role: KeyRole,
        signature: Signature,
        method: String,
        path: String,
        body: ByteArray
    ): Map<String, String> {
        val timestamp = clock()
        val nonce = nonces()
        signature.update(canonicalRequest(method, path, timestamp, nonce, body))
        return mapOf(
            "X-HomeBotManager-Device" to deviceId,
            "X-HomeBotManager-Key" to role.wireName,
            "X-HomeBotManager-Time" to timestamp.toString(),
            "X-HomeBotManager-Nonce" to nonce,
            "X-HomeBotManager-Signature" to Base64.getEncoder().encodeToString(signature.sign())
        )
    }
}
