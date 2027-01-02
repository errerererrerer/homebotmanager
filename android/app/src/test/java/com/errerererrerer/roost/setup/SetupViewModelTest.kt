package com.errerererrerer.roost.setup

import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.approvals.ApprovalError
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.http.Transport
import com.errerererrerer.roost.security.FakeSigningKeys
import com.errerererrerer.roost.security.KeyRole
import com.errerererrerer.roost.security.RequestSigner
import com.errerererrerer.roost.security.UnlockResult
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val QUIET = """{"available":true}"""
private const val BUSY = """{"available":true,"requests":[{"id":"1-a","action":"bot_add","state":"waiting"}]}"""

private class SetupTestTransport : Transport {
    val requests = mutableListOf<Triple<String, String, String>>()
    var answer: ApiResult = ApiResult.Success(QUIET)
    var postAnswer: ApiResult = ApiResult.Success("""{"id":"1-a"}""")

    override suspend fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray
    ): ApiResult {
        requests += Triple(method, headers.getValue("X-Roost-Key"), body.decodeToString())
        assertEquals("/v1/setup", path)
        return if (method == "GET") answer else postAnswer
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class SetupViewModelTest {
    private val transport = SetupTestTransport()
    private val command = SetupCommand("repo_use", target = "app")

    private suspend fun TestScope.makeSetupViewModel(): SetupViewModel {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
        val keys = FakeSigningKeys()
        keys.create(KeyRole.DEVICE)
        keys.create(KeyRole.APPROVAL)
        val signer = RequestSigner("device-id", { 1700000000L }, { "0123456789abcdef" })
        return SetupViewModel(SignedClient(transport, signer, keys, StandardTestDispatcher(testScheduler)))
    }

    @After
    fun resetSetupMainDispatcher() {
        Dispatchers.resetMain()
    }

    @Test
    fun aChangeIsSignedWithTheFingerprintAndTheListIsReadAgain() = runTest {
        val viewModel = makeSetupViewModel()
        transport.answer = ApiResult.Success(BUSY)
        viewModel.send(command) { UnlockResult.Unlocked(it) }
        advanceUntilIdle()
        assertEquals(Triple("POST", "approval", """{"action":"repo_use","target":"app"}"""), transport.requests.first())
        assertEquals("GET", transport.requests.last().first)
        assertTrue(viewModel.state.value.setup?.busy == true)
        assertEquals(false, viewModel.state.value.sending)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun aCancelledFingerprintSendsNothingAndAFailureIsShown() = runTest {
        val viewModel = makeSetupViewModel()
        viewModel.send(command) { UnlockResult.Cancelled }
        advanceUntilIdle()
        assertEquals(0, transport.requests.size)
        assertNull(viewModel.state.value.error)

        transport.postAnswer = ApiResult.Refused(409, "too many requests wait")
        viewModel.send(command) { UnlockResult.Unlocked(it) }
        advanceUntilIdle()
        assertEquals(ApprovalError.SERVER, viewModel.state.value.error)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun thePcIsAskedOftenOnlyWhileItWorks() = runTest {
        val viewModel = makeSetupViewModel()
        val watcher = launch { viewModel.watch() }
        runCurrent()
        assertEquals(1, transport.requests.size)
        advanceTimeBy(14_000)
        runCurrent()
        assertEquals(1, transport.requests.size)
        transport.answer = ApiResult.Success(BUSY)
        advanceTimeBy(1_001)
        runCurrent()
        assertEquals(2, transport.requests.size)
        advanceTimeBy(2_001)
        runCurrent()
        assertEquals(3, transport.requests.size)
        watcher.cancel()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun aServerWithoutTheProgramIsNamedAndAnErrorKeepsTheLastList() = runTest {
        val viewModel = makeSetupViewModel()
        viewModel.refresh()
        advanceUntilIdle()
        assertNotNull(viewModel.state.value.setup)
        transport.answer = ApiResult.Offline
        viewModel.refresh()
        advanceUntilIdle()
        assertNotNull(viewModel.state.value.setup)
        assertEquals(ApprovalError.OFFLINE, viewModel.state.value.error)
        listOf(ApiResult.Success("""{"available":false}"""), ApiResult.Refused(404, "not found")).forEach { answer ->
            transport.answer = answer
            viewModel.refresh()
            advanceUntilIdle()
            assertTrue(viewModel.state.value.unavailable)
            assertNull(viewModel.state.value.setup)
        }
        viewModel.viewModelScope.cancel()
    }
}
