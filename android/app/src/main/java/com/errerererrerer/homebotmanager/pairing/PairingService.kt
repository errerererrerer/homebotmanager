package com.errerererrerer.homebotmanager.pairing

import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.http.ServerAddress
import com.errerererrerer.homebotmanager.http.Transport
import com.errerererrerer.homebotmanager.security.KeyRole
import com.errerererrerer.homebotmanager.security.SigningKeys
import java.security.GeneralSecurityException
import java.security.InvalidAlgorithmParameterException
import java.security.ProviderException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

sealed interface PairingResult {
    data object Paired : PairingResult
    data object WrongCode : PairingResult
    data object Offline : PairingResult
    data object NoScreenLock : PairingResult
    data object Failed : PairingResult
}

sealed interface PairingStatus {
    data object Loading : PairingStatus
    data object NotPaired : PairingStatus
    data class Active(val pairing: Pairing) : PairingStatus
}

class PairingService(
    private val keys: SigningKeys,
    private val store: PairingStore,
    private val transportFor: (ServerAddress) -> Transport
) {
    private val mutableStatus = MutableStateFlow<PairingStatus>(PairingStatus.Loading)
    val status: StateFlow<PairingStatus> = mutableStatus

    suspend fun load() {
        val pairing = store.load()
        mutableStatus.value = pairing?.let { PairingStatus.Active(it) } ?: PairingStatus.NotPaired
    }

    suspend fun pair(address: ServerAddress, code: String, name: String): PairingResult {
        mutableStatus.value = PairingStatus.Loading
        try {
            val deviceKey = keys.create(KeyRole.DEVICE)
            val approvalKey = createApprovalKey()
            val normalizedName = name.take(40).ifEmpty { "Android" }
            val payload = JsonObject(
                mapOf(
                    "code" to JsonPrimitive(code),
                    "name" to JsonPrimitive(normalizedName),
                    "device_key" to JsonPrimitive(deviceKey),
                    "approval_key" to JsonPrimitive(approvalKey)
                )
            )
            val result = transportFor(address).send(
                "POST",
                "/v1/pair",
                emptyMap(),
                payload.toString().toByteArray(Charsets.UTF_8)
            )
            return when (result) {
                is ApiResult.Success -> {
                    val deviceId = responseDeviceId(result.body)
                        ?: throw PairingFailure(PairingResult.Failed)
                    val pairing = Pairing(address, deviceId)
                    store.save(pairing)
                    mutableStatus.value = PairingStatus.Active(pairing)
                    PairingResult.Paired
                }
                ApiResult.Offline -> throw PairingFailure(PairingResult.Offline)
                is ApiResult.Refused -> throw PairingFailure(
                    if (result.status == 403) PairingResult.WrongCode else PairingResult.Failed
                )
            }
        } catch (e: CancellationException) {
            cleanup(e)
            throw e
        } catch (e: PairingFailure) {
            return fail(e.result, e.cause)
        } catch (e: InvalidAlgorithmParameterException) {
            return fail(PairingResult.Failed, e)
        } catch (e: IllegalStateException) {
            return fail(PairingResult.Failed, e)
        } catch (e: GeneralSecurityException) {
            return fail(PairingResult.Failed, e)
        } catch (e: ProviderException) {
            return fail(PairingResult.Failed, e)
        } catch (e: Exception) {
            cleanup(e)
            throw e
        }
    }

    suspend fun unpair() {
        cleanup()
    }

    private suspend fun createApprovalKey(): String = try {
        keys.create(KeyRole.APPROVAL)
    } catch (e: CancellationException) { throw e }
    catch (e: InvalidAlgorithmParameterException) { throw PairingFailure(PairingResult.NoScreenLock, e) }
    catch (e: IllegalStateException) { throw PairingFailure(PairingResult.NoScreenLock, e) }

    private suspend fun fail(result: PairingResult, original: Throwable? = null): PairingResult {
        cleanup(original)
        return result
    }

    private suspend fun cleanup(original: Throwable? = null) {
        var failure: Throwable? = null
        withContext(NonCancellable) {
            try { keys.delete() } catch (e: Exception) { failure = e }
            try { store.clear() } catch (e: Exception) { failure = failure ?: e }
            mutableStatus.value = PairingStatus.NotPaired
        }
        val cleanupFailure = failure
        cleanupFailure?.let { throw original ?: it }
    }

    private class PairingFailure(val result: PairingResult, cause: Throwable? = null) : Exception(cause)

    private fun responseDeviceId(body: String): String? {
        val json = try {
            Json.parseToJsonElement(body) as? JsonObject
        } catch (_: IllegalArgumentException) {
            null
        } ?: return null
        val id = (json["device_id"] as? JsonPrimitive)?.takeIf { it.isString }?.content
        return id?.takeIf { isValidDeviceId(it) }
    }
}
