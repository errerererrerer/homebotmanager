package com.errerererrerer.roost.mode

import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.http.Transport
import com.errerererrerer.roost.security.FakeSigningKeys
import com.errerererrerer.roost.security.KeyRole
import com.errerererrerer.roost.security.RequestSigner
import com.errerererrerer.roost.security.UnlockResult
import com.errerererrerer.roost.security.canonicalRequest
import java.io.File
import java.security.PublicKey
import java.security.Signature
import java.util.Base64
import kotlinx.coroutines.cancel
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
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
import org.junit.Assert.assertThrows
import org.junit.Test

private data class ModeTestRequest(
    val method: String,
    val path: String,
    val headers: Map<String, String>,
    val body: ByteArray
)

private class ModeTestTransport : Transport {
    val requests = mutableListOf<ModeTestRequest>()
    val responses = ArrayDeque<ApiResult>()
    var defaultResult: ApiResult = ApiResult.Offline
    var pending: CompletableDeferred<ApiResult>? = null

    override suspend fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray
    ): ApiResult {
        requests += ModeTestRequest(method, path, headers, body)
        pending?.let { return it.await() }
        return if (responses.isEmpty()) defaultResult else responses.removeFirst()
    }
}

private suspend fun createModeKeys(): FakeSigningKeys {
    val keys = FakeSigningKeys()
    keys.create(KeyRole.DEVICE)
    keys.create(KeyRole.APPROVAL)
    return keys
}

private fun makeModeClient(
    keys: FakeSigningKeys,
    transport: Transport,
    dispatcher: CoroutineDispatcher
) = SignedClient(
    transport,
    RequestSigner("device-id", { 1700000000L }, { "0123456789abcdef" }),
    keys,
    dispatcher
)

private fun verifyModeSignature(request: ModeTestRequest, publicKey: PublicKey) {
    val verifier = Signature.getInstance("SHA256withECDSA")
    verifier.initVerify(publicKey)
    verifier.update(
        canonicalRequest(
            request.method,
            request.path,
            request.headers.getValue("X-Roost-Time").toLong(),
            request.headers.getValue("X-Roost-Nonce"),
            request.body
        )
    )
    val signature = Base64.getDecoder().decode(request.headers.getValue("X-Roost-Signature"))
    assertEquals(true, verifier.verify(signature))
}

@OptIn(ExperimentalCoroutinesApi::class)
class ModeViewModelTest {
    private val jobId = "0123456789abcdef0123456789abcdef"

    private fun TestScope.useModeTestMain() {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
    }

    private suspend fun TestScope.failedJobState(body: String): ModeState {
        useModeTestMain()
        val transport = ModeTestTransport()
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.responses += ApiResult.Success(body)
        val keys = createModeKeys()
        val viewModel = ModeViewModel(
            makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
        )

        viewModel.switchTo("mistral") { signature -> UnlockResult.Unlocked(signature) }
        advanceUntilIdle()
        return viewModel.state.value
    }

    @After
    fun resetModeMainDispatcher() {
        Dispatchers.resetMain()
    }

    @Test
    fun fullFlowPollsEveryThreeSecondsAndUsesBothKeys() = runTest {
        useModeTestMain()
        val transport = ModeTestTransport()
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.responses += ApiResult.Success("{\"status\":\"waiting\"}")
        transport.responses += ApiResult.Success("{\"status\":\"running\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\"}")
        val keys = createModeKeys()
        val viewModel = ModeViewModel(
            makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
        )

        viewModel.switchTo("mistral") { signature -> UnlockResult.Unlocked(signature) }
        runCurrent()

        assertEquals(2, transport.requests.size)
        assertEquals(ModeState.Switching("mistral"), viewModel.state.value)
        val post = transport.requests[0]
        val firstGet = transport.requests[1]
        assertEquals("POST", post.method)
        assertEquals("/v1/mode", post.path)
        assertEquals("{\"mode\":\"mistral\"}", post.body.decodeToString())
        assertEquals("approval", post.headers.getValue("X-Roost-Key"))
        assertEquals("GET", firstGet.method)
        assertEquals("/v1/mode/$jobId", firstGet.path)
        assertEquals("device", firstGet.headers.getValue("X-Roost-Key"))
        verifyModeSignature(post, keys.publicKey(KeyRole.APPROVAL))
        verifyModeSignature(firstGet, keys.publicKey(KeyRole.DEVICE))

        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(3, transport.requests.size)
        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(4, transport.requests.size)
        assertEquals(ModeState.Done("mistral"), viewModel.state.value)
        viewModel.dismiss()
        assertEquals(ModeState.Idle, viewModel.state.value)
    }

    @Test
    fun cancelledUnlockReturnsIdleWithoutSending() = runTest {
        useModeTestMain()
        val transport = ModeTestTransport()
        val keys = createModeKeys()
        val viewModel = ModeViewModel(
            makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
        )

        viewModel.switchTo("qwen") { UnlockResult.Cancelled }
        advanceUntilIdle()

        assertEquals(ModeState.Idle, viewModel.state.value)
        assertEquals(0, transport.requests.size)
    }

    @Test
    fun missingApprovalKeyFailsWithoutUnlockOrSending() = runTest {
        useModeTestMain()
        val transport = ModeTestTransport()
        val viewModel = ModeViewModel(
            makeModeClient(FakeSigningKeys(), transport, StandardTestDispatcher(testScheduler))
        )
        var unlockCalled = false

        viewModel.switchTo("mistral") { signature ->
            unlockCalled = true
            UnlockResult.Unlocked(signature)
        }
        advanceUntilIdle()

        assertEquals(ModeState.Failed(ModeError.NO_KEY), viewModel.state.value)
        assertEquals(false, unlockCalled)
        assertEquals(0, transport.requests.size)
    }

    @Test
    fun unavailableUnlockMapsToError() = runTest {
        useModeTestMain()
        val transport = ModeTestTransport()
        val keys = createModeKeys()
        val viewModel = ModeViewModel(
            makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
        )

        viewModel.switchTo("mistral") { UnlockResult.Unavailable }
        advanceUntilIdle()

        assertEquals(ModeState.Failed(ModeError.UNLOCK_UNAVAILABLE), viewModel.state.value)
        assertEquals(0, transport.requests.size)
    }

    @Test
    fun postFailuresMapToModeErrors() = runTest {
        useModeTestMain()
        val cases = listOf(
            ApiResult.Refused(409, "") to ModeError.BUSY,
            ApiResult.Refused(401, "") to ModeError.UNPAIRED,
            ApiResult.Refused(500, "") to ModeError.SERVER,
            ApiResult.Offline to ModeError.OFFLINE,
            ApiResult.Success("not JSON") to ModeError.SERVER
        )

        cases.forEach { (response, expectedError) ->
            val transport = ModeTestTransport()
            transport.defaultResult = response
            val keys = createModeKeys()
            val viewModel = ModeViewModel(
                makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
            )

            viewModel.switchTo("mistral") { signature -> UnlockResult.Unlocked(signature) }
            advanceUntilIdle()

            assertEquals(ModeState.Failed(expectedError), viewModel.state.value)
            assertEquals(1, transport.requests.size)
        }
    }

    @Test
    fun pollingOfflineKeepsWaitingAndClearsFlagOnNextResponse() = runTest {
        useModeTestMain()
        val transport = ModeTestTransport()
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.responses += ApiResult.Offline
        transport.responses += ApiResult.Success("{\"status\":\"waiting\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\"}")
        val keys = createModeKeys()
        val viewModel = ModeViewModel(
            makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
        )

        viewModel.switchTo("qwen") { signature -> UnlockResult.Unlocked(signature) }
        runCurrent()
        assertEquals(2, transport.requests.size)
        assertEquals(ModeState.Switching("qwen", offline = true), viewModel.state.value)

        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(3, transport.requests.size)
        assertEquals(ModeState.Switching("qwen"), viewModel.state.value)

        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(4, transport.requests.size)
        assertEquals(ModeState.Done("qwen"), viewModel.state.value)
    }

    @Test
    fun pollingFailuresMapToErrors() = runTest {
        useModeTestMain()
        val cases = listOf(
            ApiResult.Refused(404, "") to ModeError.FORGOTTEN,
            ApiResult.Success("not JSON") to ModeError.SERVER
        )

        cases.forEach { (response, expectedError) ->
            val transport = ModeTestTransport()
            transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
            transport.responses += response
            val keys = createModeKeys()
            val viewModel = ModeViewModel(
                makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
            )

            viewModel.switchTo("mistral") { signature -> UnlockResult.Unlocked(signature) }
            advanceUntilIdle()

            assertEquals(ModeState.Failed(expectedError), viewModel.state.value)
            assertEquals(2, transport.requests.size)
        }
    }

    @Test
    fun knownFailureDetailsMapToSpecificErrors() {
        val cases = listOf(
            "bots busy" to ModeError.BOTS_BUSY,
            "order running" to ModeError.ORDER_RUNNING,
            "bot settings not supported" to ModeError.BOT_SETTINGS_NOT_SUPPORTED,
            "context too small" to ModeError.CONTEXT_TOO_SMALL,
            "unload failed" to ModeError.UNLOAD_FAILED,
            "load failed" to ModeError.LOAD_FAILED,
            "test failed" to ModeError.TEST_FAILED,
            "bot settings not saved" to ModeError.BOT_SETTINGS_NOT_SAVED
        )

        cases.forEach { (detail, error) ->
            assertEquals(ModeState.Failed(error), modeFailure(detail, null))
        }
    }

    @Test
    fun knownFailuresMapRestoreAndPreserveRawReason() {
        assertEquals(
            ModeState.Failed(
                ModeError.BOTS_BUSY,
                "previous model restored",
                ModeRestore.RESTORED
            ),
            modeFailure("bots busy", "previous model restored")
        )
        assertEquals(
            ModeState.Failed(
                ModeError.LOAD_FAILED,
                "previous model not restored",
                ModeRestore.NOT_RESTORED
            ),
            modeFailure("load failed", "previous model not restored")
        )
        assertEquals(
            ModeState.Failed(ModeError.TEST_FAILED, "raw reason"),
            modeFailure("test failed", "raw reason")
        )
    }

    @Test
    fun unknownFailureDetailsKeepScriptFallback() {
        assertEquals(
            ModeState.Failed(ModeError.SCRIPT, "output"),
            modeFailure("script failed", "output")
        )
        assertEquals(
            ModeState.Failed(ModeError.SCRIPT, "script failed"),
            modeFailure("script failed", null)
        )
        assertEquals(
            ModeState.Failed(ModeError.SCRIPT, "future output"),
            modeFailure("future failure", "future output")
        )
        assertEquals(ModeState.Failed(ModeError.SCRIPT), modeFailure(null, null))
        assertEquals(
            ModeState.Failed(ModeError.SCRIPT, "raw output"),
            modeFailure(null, "raw output")
        )
        assertEquals(
            ModeState.Failed(ModeError.SCRIPT, "previous model restored"),
            modeFailure("future failure", "previous model restored")
        )
    }

    @Test
    fun pollingUsesDetailForKnownFailureAndRestore() = runTest {
        val state = failedJobState(
            "{\"status\":\"failed\",\"detail\":\"bots busy\",\"reason\":\"previous model restored\"}"
        )

        assertEquals(
            ModeState.Failed(
                ModeError.BOTS_BUSY,
                "previous model restored",
                ModeRestore.RESTORED
            ),
            state
        )
    }

    @Test
    fun failedJobUsesReasonThenDetail() = runTest {
        useModeTestMain()
        val cases = listOf(
            "{\"status\":\"failed\",\"detail\":\"script failed\",\"reason\":\"output\"}" to "output",
            "{\"status\":\"failed\",\"detail\":\"script failed\"}" to "script failed"
        )

        cases.forEach { (body, expectedReason) ->
            val transport = ModeTestTransport()
            transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
            transport.responses += ApiResult.Success(body)
            val keys = createModeKeys()
            val viewModel = ModeViewModel(
                makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
            )

            viewModel.switchTo("mistral") { signature -> UnlockResult.Unlocked(signature) }
            advanceUntilIdle()

            assertEquals(ModeState.Failed(ModeError.SCRIPT, expectedReason), viewModel.state.value)
        }
    }

    @Test
    fun switchingContinuesAfterTenMinutes() = runTest {
        useModeTestMain()
        val transport = ModeTestTransport()
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.defaultResult = ApiResult.Success("{\"status\":\"waiting\"}")
        val keys = createModeKeys()
        val viewModel = ModeViewModel(
            makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
        )

        viewModel.switchTo("mistral") { signature -> UnlockResult.Unlocked(signature) }
        runCurrent()
        advanceTimeBy(600_000)
        runCurrent()

        assertEquals(ModeState.Switching("mistral"), viewModel.state.value)
        assertEquals(202, transport.requests.size)
        viewModel.viewModelScope.cancel()
        runCurrent()
    }

    @Test
    fun secondSwitchWhileActiveSendsOnlyOneRequest() = runTest {
        useModeTestMain()
        val transport = ModeTestTransport()
        val pending = CompletableDeferred<ApiResult>()
        transport.pending = pending
        val keys = createModeKeys()
        val viewModel = ModeViewModel(
            makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
        )

        viewModel.switchTo("mistral") { signature -> UnlockResult.Unlocked(signature) }
        viewModel.switchTo("qwen") { signature -> UnlockResult.Unlocked(signature) }
        runCurrent()
        assertEquals(1, transport.requests.size)
        assertEquals(ModeState.Switching("mistral"), viewModel.state.value)

        pending.complete(ApiResult.Refused(500, ""))
        advanceUntilIdle()
        assertEquals(ModeState.Failed(ModeError.SERVER), viewModel.state.value)
        assertEquals(1, transport.requests.size)
    }

    @Test
    fun modelResourcesUseStateLabelsWithoutOldKeys() {
        val directories = mutableListOf("values")
        if (File("src/main/res/values-pl").exists()) {
            directories += "values-pl"
        }
        val requiredKeys = listOf(
            "model_loaded",
            "model_on_disk",
            "model_used_by_bots",
            "mode_previous_restored",
            "mode_previous_not_restored",
            "mode_error_bots_busy",
            "mode_error_bot_settings_not_supported",
            "mode_error_context_too_small",
            "mode_error_unload_failed",
            "mode_error_load_failed",
            "mode_error_test_failed",
            "mode_error_bot_settings_not_saved"
        )
        directories.forEach { directory ->
            val text = File("src/main/res/$directory/strings.xml").readText()
            requiredKeys.forEach { key ->
                assertEquals(true, text.contains("<string name=\"$key\">"))
            }
            assertEquals(true, text.contains("<string name=\"model_active\">"))
            assertEquals(true, text.contains("<string name=\"model_inactive\">"))
            assertEquals(true, text.contains("<string name=\"model_unknown\">"))
            assertEquals(false, text.contains("<string name=\"model_named\">"))
        }
    }

    @Test
    fun invalidModeAndDismissRulesAreEnforced() = runTest {
        useModeTestMain()
        val transport = ModeTestTransport()
        val keys = createModeKeys()
        val viewModel = ModeViewModel(
            makeModeClient(keys, transport, StandardTestDispatcher(testScheduler))
        )

        assertThrows(IllegalArgumentException::class.java) {
            viewModel.switchTo("") { UnlockResult.Cancelled }
        }
        assertEquals(0, transport.requests.size)

        viewModel.switchTo("custom") { signature -> UnlockResult.Unlocked(signature) }
        advanceUntilIdle()

        assertEquals(1, transport.requests.size)
        assertEquals("{\"mode\":\"custom\"}", transport.requests[0].body.decodeToString())
        assertEquals(ModeState.Failed(ModeError.OFFLINE), viewModel.state.value)
        viewModel.dismiss()
        assertEquals(ModeState.Idle, viewModel.state.value)

        viewModel.switchTo("mistral") { UnlockResult.Unavailable }
        viewModel.dismiss()
        assertEquals(ModeState.Unlocking, viewModel.state.value)
        advanceUntilIdle()
        assertEquals(ModeState.Failed(ModeError.UNLOCK_UNAVAILABLE), viewModel.state.value)
        viewModel.dismiss()
        assertEquals(ModeState.Idle, viewModel.state.value)
    }
}
