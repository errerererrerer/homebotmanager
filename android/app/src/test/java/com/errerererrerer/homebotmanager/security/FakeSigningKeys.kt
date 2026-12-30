package com.errerererrerer.homebotmanager.security

import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.PublicKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.Base64

class FakeSigningKeys(
    private val createFailure: Throwable? = null
) : SigningKeys {
    private val pairs = mutableMapOf<KeyRole, KeyPair>()
    var createFailureRole: KeyRole? = null
    var deleteFailure: Throwable? = null
    var deleteCount = 0
        private set

    override suspend fun create(role: KeyRole): String {
        if (createFailureRole == null || createFailureRole == role) {
            createFailure?.let { throw it }
        }
        val generator = KeyPairGenerator.getInstance("EC")
        generator.initialize(ECGenParameterSpec("secp256r1"))
        val pair = generator.generateKeyPair()
        pairs[role] = pair
        return Base64.getEncoder().encodeToString(pair.public.encoded)
    }

    override suspend fun signature(role: KeyRole): Signature? {
        val pair = pairs[role] ?: return null
        return Signature.getInstance("SHA256withECDSA").apply { initSign(pair.private) }
    }

    override suspend fun delete() {
        deleteCount += 1
        pairs.clear()
        deleteFailure?.let { throw it }
    }

    fun publicKey(role: KeyRole): PublicKey =
        requireNotNull(pairs[role]) { "Missing $role key" }.public
}
