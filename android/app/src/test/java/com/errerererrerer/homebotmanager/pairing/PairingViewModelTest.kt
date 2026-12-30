package com.errerererrerer.homebotmanager.pairing

import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.http.ServerAddress
import com.errerererrerer.homebotmanager.http.Transport
import com.errerererrerer.homebotmanager.security.FakeSigningKeys
import com.errerererrerer.homebotmanager.security.KeyRole
import java.security.InvalidAlgorithmParameterException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

private data class ViewModelSentRequest(val method: String, val path: String, val body: ByteArray)

private class ViewModelMemoryStore : PairingStore {
    var saved: Pairing? = null

    override suspend fun load(): Pairing? = saved
    override suspend fun save(pairing: Pairing) {
        saved = pairing
    }
    override suspend fun clear() {
        saved = null
    }
}

private class ViewModelTransport : Transport {
    val requests = mutableListOf<ViewModelSentRequest>()
    var result: ApiResult = ApiResult.Offline
    var pending: CompletableDeferred<ApiResult>? = null

    override suspend fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray
    ): ApiResult {
        requests += ViewModelSentRequest(method, path, body)
        return pending?.await() ?: result
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class PairingViewModelTest {
    private val validAddress = "pc.tail1.ts.net"
    private val deviceId = "0123456789abcdef0123456789abcdef"

    private fun TestScope.useTestMain() {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
    }

    private fun makeViewModel(
        transport: ViewModelTransport,
        keys: FakeSigningKeys = FakeSigningKeys(),
        store: ViewModelMemoryStore = ViewModelMemoryStore()
    ): PairingViewModel {
        val service = PairingService(keys, store) { transport }
        return PairingViewModel(service, "TestPhone")
    }

    private fun sentCode(request: ViewModelSentRequest): String =
        Json.parseToJsonElement(request.body.decodeToString())
            .jsonObject.getValue("code").jsonPrimitive.content

    @After
    fun resetMainDispatcher() {
        Dispatchers.resetMain()
    }

    @Test
    fun invalidAddressDoesNotSend() = runTest {
        useTestMain()
        val transport = ViewModelTransport()
        val viewModel = makeViewModel(transport)
        viewModel.setAddress("not a server")
        viewModel.setCode("1234")

        viewModel.pair()
        advanceUntilIdle()

        assertEquals(PairingError.INVALID_ADDRESS, viewModel.state.value.error)
        assertEquals(0, transport.requests.size)
        assertFalse(viewModel.state.value.busy)
    }

    @Test
    fun emptyCodeDoesNotSend() = runTest {
        useTestMain()
        val transport = ViewModelTransport()
        val viewModel = makeViewModel(transport)
        viewModel.setAddress(validAddress)
        viewModel.setCode("   ")

        viewModel.pair()
        advanceUntilIdle()

        assertEquals(PairingError.EMPTY_CODE, viewModel.state.value.error)
        assertEquals(0, transport.requests.size)
        assertFalse(viewModel.state.value.busy)
    }

    @Test
    fun successfulPairTrimsCodeAndFinishes() = runTest {
        useTestMain()
        val transport = ViewModelTransport()
        transport.result = ApiResult.Success("{\"device_id\":\"$deviceId\"}")
        val store = ViewModelMemoryStore()
        val viewModel = makeViewModel(transport, store = store)
        viewModel.setAddress(" PC.tail1.ts.net/ ")
        viewModel.setCode("  1234567890  ")

        viewModel.pair()
        advanceUntilIdle()

        assertEquals(1, transport.requests.size)
        val request = transport.requests.single()
        assertEquals("POST", request.method)
        assertEquals("/v1/pair", request.path)
        assertEquals("1234567890", sentCode(request))
        assertEquals(Pairing(ServerAddress("https://pc.tail1.ts.net"), deviceId), store.saved)
        assertFalse(viewModel.state.value.busy)
        assertEquals(null, viewModel.state.value.error)
    }

    @Test
    fun pairingResultsMapToErrorsAndWrongCodeClearsOnlyCode() = runTest {
        useTestMain()
        val cases = listOf(
            ApiResult.Refused(403, "") to PairingError.WRONG_CODE,
            ApiResult.Offline to PairingError.OFFLINE,
            ApiResult.Refused(500, "") to PairingError.FAILED
        )
        cases.forEach { (response, expectedError) ->
            val transport = ViewModelTransport()
            transport.result = response
            val viewModel = makeViewModel(transport)
            viewModel.setAddress(validAddress)
            viewModel.setCode("  1234  ")

            viewModel.pair()
            advanceUntilIdle()

            assertEquals(expectedError, viewModel.state.value.error)
            assertEquals(if (expectedError == PairingError.WRONG_CODE) "" else "1234",
                viewModel.state.value.code)
            assertFalse(viewModel.state.value.busy)
        }
    }

    @Test
    fun noScreenLockMapsToItsErrorAndKeepsCode() = runTest {
        useTestMain()
        val keys = FakeSigningKeys(InvalidAlgorithmParameterException())
        keys.createFailureRole = KeyRole.APPROVAL
        val transport = ViewModelTransport()
        val viewModel = makeViewModel(transport, keys = keys)
        viewModel.setAddress(validAddress)
        viewModel.setCode("1234")

        viewModel.pair()
        advanceUntilIdle()

        assertEquals(PairingError.NO_SCREEN_LOCK, viewModel.state.value.error)
        assertEquals("1234", viewModel.state.value.code)
        assertEquals(0, transport.requests.size)
        assertFalse(viewModel.state.value.busy)
    }

    @Test
    fun changingFieldsClearsError() = runTest {
        useTestMain()
        val viewModel = makeViewModel(ViewModelTransport())
        viewModel.setAddress(validAddress)
        viewModel.setCode(" ")
        viewModel.pair()
        advanceUntilIdle()
        assertEquals(PairingError.EMPTY_CODE, viewModel.state.value.error)

        viewModel.setAddress("pc.other.ts.net")
        assertEquals(null, viewModel.state.value.error)
        viewModel.setCode(" ")
        viewModel.pair()
        advanceUntilIdle()
        assertEquals(PairingError.EMPTY_CODE, viewModel.state.value.error)
        viewModel.setCode("1234")
        assertEquals(null, viewModel.state.value.error)
    }

    @Test
    fun secondPairWhileBusySendsOnlyOneRequest() = runTest {
        useTestMain()
        val transport = ViewModelTransport()
        val pending = CompletableDeferred<ApiResult>()
        transport.pending = pending
        val viewModel = makeViewModel(transport)
        viewModel.setAddress(validAddress)
        viewModel.setCode("1234")

        viewModel.pair()
        viewModel.pair()
        advanceUntilIdle()

        assertEquals(1, transport.requests.size)
        assertEquals(true, viewModel.state.value.busy)
        pending.complete(ApiResult.Success("{\"device_id\":\"$deviceId\"}"))
        advanceUntilIdle()
        assertFalse(viewModel.state.value.busy)
        assertEquals(null, viewModel.state.value.error)
    }
}
