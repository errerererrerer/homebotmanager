package com.errerererrerer.homebotmanager.pairing

import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.http.ServerAddress
import com.errerererrerer.homebotmanager.http.Transport
import com.errerererrerer.homebotmanager.security.FakeSigningKeys
import com.errerererrerer.homebotmanager.security.KeyRole
import java.security.GeneralSecurityException
import java.security.InvalidAlgorithmParameterException
import java.security.ProviderException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertSame
import org.junit.Assert.fail
import org.junit.Test

private data class SentRequest(val method: String, val path: String, val headers: Map<String, String>, val body: ByteArray)

private class MemoryStore : PairingStore {
    var saved: Pairing? = null
    var saveCount = 0
    var clearCount = 0
    var saveFailure: Throwable? = null
    var clearFailure: Throwable? = null

    override suspend fun load(): Pairing? = saved
    override suspend fun save(pairing: Pairing) {
        saveCount += 1
        saveFailure?.let { throw it }
        saved = pairing
    }
    override suspend fun clear() {
        saved = null
        clearCount += 1
        clearFailure?.let { throw it }
    }
}

private class FakeTransport(var result: ApiResult) : Transport {
    val requests = mutableListOf<SentRequest>()
    var failure: Throwable? = null

    override suspend fun send(method: String, path: String, headers: Map<String, String>, body: ByteArray): ApiResult {
        requests += SentRequest(method, path, headers, body)
        failure?.let { throw it }
        return result
    }
}

class PairingServiceTest {
    private val address = ServerAddress("https://pc.tail1.ts.net")
    private val deviceId = "0123456789abcdef0123456789abcdef"

    private fun makeService(keys: FakeSigningKeys, store: MemoryStore, transport: FakeTransport) = PairingService(keys, store) { transport }

    private fun json(request: SentRequest) = Json.parseToJsonElement(request.body.decodeToString()).jsonObject

    private fun assertCleaned(keys: FakeSigningKeys, store: MemoryStore, service: PairingService, saves: Int = 0) {
        assertEquals(1, keys.deleteCount)
        assertEquals(saves, store.saveCount)
        assertEquals(1, store.clearCount)
        assertEquals(PairingStatus.NotPaired, service.status.value)
    }

    @Test
    fun pairSavesDeviceAndSendsFourUnsignedFields() = runTest {
        val keys = FakeSigningKeys()
        val store = MemoryStore()
        val transport = FakeTransport(ApiResult.Success("{\"device_id\":\"$deviceId\"}"))
        val service = makeService(keys, store, transport)
        val result = service.pair(address, "1234567890", "x".repeat(50))
        assertEquals(PairingResult.Paired, result)
        assertEquals(Pairing(address, deviceId), store.saved)
        assertEquals(PairingStatus.Active(Pairing(address, deviceId)), service.status.value)
        assertEquals(1, transport.requests.size)
        val request = transport.requests.single()
        assertEquals("POST", request.method)
        assertEquals("/v1/pair", request.path)
        assertEquals(emptyMap<String, String>(), request.headers)
        val payload = json(request)
        assertEquals(setOf("code", "name", "device_key", "approval_key"), payload.keys)
        assertEquals(40, payload.getValue("name").jsonPrimitive.content.length)
        assertNotEquals(payload.getValue("device_key").jsonPrimitive.content,
            payload.getValue("approval_key").jsonPrimitive.content)
    }

    @Test
    fun pairUsesAndroidForEmptyName() = runTest {
        listOf("" to "Android", "   " to "   ").forEach { (name, expected) ->
            val store = MemoryStore()
            val transport = FakeTransport(ApiResult.Success("{\"device_id\":\"$deviceId\"}"))
            val service = makeService(FakeSigningKeys(), store, transport)
            assertEquals(PairingResult.Paired, service.pair(address, "code", name))
            assertEquals(expected, json(transport.requests.single()).getValue("name").jsonPrimitive.content)
        }
    }

    @Test
    fun failedPairingResultsCleanKeysAndStore() = runTest {
        val cases = listOf(
            ApiResult.Refused(403, "") to PairingResult.WrongCode,
            ApiResult.Offline to PairingResult.Offline,
            ApiResult.Refused(500, "") to PairingResult.Failed,
            ApiResult.Success("{\"device_id\":\"bad\"}") to PairingResult.Failed
        )
        cases.forEach { (response, expected) ->
            val keys = FakeSigningKeys()
            val store = MemoryStore()
            val service = makeService(keys, store, FakeTransport(response))
            assertEquals(expected, service.pair(address, "code", "Phone"))
            assertCleaned(keys, store, service)
        }
    }

    @Test
    fun pairingExceptionsMapToResultsAndCleanUp() = runTest {
        val cases = listOf(
            Triple(KeyRole.APPROVAL, InvalidAlgorithmParameterException(), PairingResult.NoScreenLock),
            Triple(KeyRole.APPROVAL, IllegalStateException(), PairingResult.NoScreenLock),
            Triple(KeyRole.DEVICE, InvalidAlgorithmParameterException(), PairingResult.Failed),
            Triple(KeyRole.DEVICE, IllegalStateException(), PairingResult.Failed),
            Triple(KeyRole.APPROVAL, GeneralSecurityException(), PairingResult.Failed),
            Triple(KeyRole.APPROVAL, ProviderException("failure"), PairingResult.Failed)
        )
        cases.forEach { (role, failure, expected) ->
            val keys = FakeSigningKeys(failure)
            keys.createFailureRole = role
            val store = MemoryStore()
            val service = makeService(keys, store, FakeTransport(ApiResult.Offline))
            assertEquals(expected, service.pair(address, "code", "Phone"))
            assertCleaned(keys, store, service)
        }
    }

    @Test
    fun failedSaveReturnsFailedAndCleansUp() = runTest {
        val keys = FakeSigningKeys()
        val store = MemoryStore()
        store.saveFailure = IllegalStateException("commit failed")
        val transport = FakeTransport(ApiResult.Success("{\"device_id\":\"$deviceId\"}"))
        val service = makeService(keys, store, transport)
        assertEquals(PairingResult.Failed, service.pair(address, "code", "Phone"))
        assertCleaned(keys, store, service, saves = 1)
        assertEquals(null, store.saved)
    }

    private suspend fun cleanupFailureState(original: Throwable): Triple<Int, Int, PairingStatus> {
        val keys = FakeSigningKeys()
        keys.deleteFailure = RuntimeException("delete failed")
        val store = MemoryStore()
        store.clearFailure = RuntimeException("clear failed")
        val transport = FakeTransport(ApiResult.Offline)
        transport.failure = original
        val service = makeService(keys, store, transport)
        try {
            service.pair(address, "code", "Phone")
            fail("Expected original exception")
        } catch (e: Exception) {
            assertSame(original, e)
        }
        return Triple(keys.deleteCount, store.clearCount, service.status.value)
    }

    @Test
    fun cleanupFailuresRethrowOriginalException() = runTest {
        assertEquals(Triple(1, 1, PairingStatus.NotPaired),
            cleanupFailureState(RuntimeException("transport failed")))
    }

    @Test
    fun cancellationRethrowsOriginalAfterCleanupFailures() = runTest {
        assertEquals(Triple(1, 1, PairingStatus.NotPaired),
            cleanupFailureState(CancellationException("cancelled")))
    }

    @Test
    fun loadAndUnpairUpdateStatus() = runTest {
        val keys = FakeSigningKeys()
        val store = MemoryStore()
        val service = makeService(keys, store, FakeTransport(ApiResult.Offline))
        assertEquals(PairingStatus.Loading, service.status.value)
        service.load()
        assertEquals(PairingStatus.NotPaired, service.status.value)
        val pairing = Pairing(address, deviceId)
        store.saved = pairing
        service.load()
        assertEquals(PairingStatus.Active(pairing), service.status.value)
        service.unpair()
        assertEquals(1, keys.deleteCount)
        assertEquals(1, store.clearCount)
        assertEquals(null, store.saved)
        assertEquals(PairingStatus.NotPaired, service.status.value)
    }
}
