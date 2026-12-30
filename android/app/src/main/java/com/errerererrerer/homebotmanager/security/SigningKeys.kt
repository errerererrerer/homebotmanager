package com.errerererrerer.homebotmanager.security

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.Base64
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.withContext

interface SigningKeys {
    suspend fun create(role: KeyRole): String
    suspend fun signature(role: KeyRole): Signature?
    suspend fun delete()
}

class KeystoreSigningKeys(private val dispatcher: CoroutineDispatcher) : SigningKeys {
    override suspend fun create(role: KeyRole): String = withContext(dispatcher) {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val builder = KeyGenParameterSpec.Builder(alias(role), KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
        if (role == KeyRole.APPROVAL) {
            builder.setUserAuthenticationRequired(true)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                builder.setUserAuthenticationParameters(
                    0,
                    KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL
                )
            }
        }
        val generator = KeyPairGenerator.getInstance(
            KeyProperties.KEY_ALGORITHM_EC,
            "AndroidKeyStore"
        )
        generator.initialize(builder.build())
        val keyPair = generator.generateKeyPair()
        Base64.getEncoder().encodeToString(keyPair.public.encoded)
    }

    override suspend fun signature(role: KeyRole): Signature? = withContext(dispatcher) {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val alias = alias(role)
        if (!keyStore.containsAlias(alias)) {
            null
        } else {
            try {
                val privateKey = keyStore.getKey(alias, null) as? PrivateKey
                if (privateKey == null) {
                    null
                } else {
                    Signature.getInstance("SHA256withECDSA").apply { initSign(privateKey) }
                }
            } catch (_: KeyPermanentlyInvalidatedException) {
                null
            }
        }
    }

    override suspend fun delete() = withContext(dispatcher) {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        KeyRole.entries.forEach { role ->
            val alias = alias(role)
            if (keyStore.containsAlias(alias)) {
                keyStore.deleteEntry(alias)
            }
        }
    }

    private fun alias(role: KeyRole): String = when (role) {
        KeyRole.DEVICE -> "homebotmanager-device"
        KeyRole.APPROVAL -> "homebotmanager-approval"
    }
}
