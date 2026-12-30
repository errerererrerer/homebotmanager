package com.errerererrerer.homebotmanager.http

import com.errerererrerer.homebotmanager.security.KeyRole
import com.errerererrerer.homebotmanager.security.RequestSigner
import com.errerererrerer.homebotmanager.security.SigningKeys
import java.security.GeneralSecurityException
import java.security.ProviderException
import java.security.Signature
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.withContext

class SignedClient(
    private val transport: Transport,
    private val signer: RequestSigner,
    private val keys: SigningKeys,
    private val dispatcher: CoroutineDispatcher
) {
    suspend fun get(path: String): ApiResult =
        send("GET", path, ByteArray(0), KeyRole.DEVICE)

    suspend fun post(path: String, json: String): ApiResult =
        send("POST", path, json.toByteArray(Charsets.UTF_8), KeyRole.DEVICE)

    suspend fun postBytes(path: String, body: ByteArray): ApiResult =
        send(
            "POST",
            path,
            body,
            KeyRole.DEVICE,
            extraHeaders = mapOf("Content-Type" to "application/octet-stream")
        )

    suspend fun approvalSignature(): Signature? = try {
        withContext(dispatcher) {
            keys.signature(KeyRole.APPROVAL)
        }
    } catch (e: CancellationException) {
        throw e
    } catch (_: GeneralSecurityException) {
        null
    } catch (_: ProviderException) {
        null
    }

    suspend fun postApproved(path: String, json: String, signature: Signature): ApiResult =
        send("POST", path, json.toByteArray(Charsets.UTF_8), KeyRole.APPROVAL, signature)

    private suspend fun send(
        method: String,
        path: String,
        body: ByteArray,
        role: KeyRole,
        suppliedSignature: Signature? = null,
        extraHeaders: Map<String, String> = emptyMap()
    ): ApiResult {
        val headers = try {
            val signature = suppliedSignature
                ?: withContext(dispatcher) { keys.signature(role) }
                ?: return ApiResult.Refused(401, "")
            withContext(dispatcher) {
                signer.headers(role, signature, method, path, body)
            }
        } catch (e: CancellationException) {
            throw e
        } catch (_: GeneralSecurityException) {
            return ApiResult.Refused(0, "signing failed")
        } catch (_: ProviderException) {
            return ApiResult.Refused(0, "signing failed")
        }
        return transport.send(method, path, headers + extraHeaders, body)
    }
}
