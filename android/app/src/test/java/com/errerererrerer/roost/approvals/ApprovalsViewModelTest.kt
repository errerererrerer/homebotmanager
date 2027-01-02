package com.errerererrerer.roost.approvals

import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.http.Transport
import com.errerererrerer.roost.security.FakeSigningKeys
import com.errerererrerer.roost.security.KeyRole
import com.errerererrerer.roost.security.RequestSigner
import com.errerererrerer.roost.security.UnlockResult
import com.errerererrerer.roost.security.canonicalRequest
import java.security.Signature
import java.util.Base64
import kotlinx.coroutines.CompletableDeferred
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
import org.junit.Test

private data class ApprovalTestRequest(
    val method: String,
    val path: String,
    val headers: Map<String, String>,
    val body: ByteArray
)

private class ApprovalTestTransport : Transport {
    val requests = mutableListOf<ApprovalTestRequest>()
    val responses = ArrayDeque<ApiResult>()
    var defaultResult: ApiResult = ApiResult.Success("{\"open\":[]}")
    var pending: CompletableDeferred<ApiResult>? = null

    override suspend fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray
    ): ApiResult {
        requests += ApprovalTestRequest(method, path, headers, body)
        pending?.let { return it.await() }
        return if (responses.isEmpty()) defaultResult else responses.removeFirst()
    }
}

private data class ApprovalFixture(
    val viewModel: ApprovalsViewModel,
    val client: SignedClient,
    val transport: ApprovalTestTransport,
    val keys: FakeSigningKeys
)

private suspend fun TestScope.makeApprovalFixture(withApprovalKey: Boolean = true): ApprovalFixture {
    val transport = ApprovalTestTransport()
    val keys = FakeSigningKeys()
    keys.create(KeyRole.DEVICE)
    if (withApprovalKey) keys.create(KeyRole.APPROVAL)
    val client = SignedClient(
        transport,
        RequestSigner("device-id", { 1700000000L }, { "0123456789abcdef" }),
        keys,
        StandardTestDispatcher(testScheduler)
    )
    return ApprovalFixture(ApprovalsViewModel(client), client, transport, keys)
}

private fun question(id: String = "order-1", hash: String = "old-hash") =
    Question(id = id, title = "Review", sha256 = hash, text = "# Plan")

private fun questionsBody(question: Question): String =
    "{\"open\":[{\"id\":\"${question.id}\",\"title\":\"${question.title}\"," +
        "\"text\":\"${question.text}\",\"sha256\":\"${question.sha256}\"}],\"recent\":[]}"

private fun assertApprovalSignature(request: ApprovalTestRequest, keys: FakeSigningKeys) {
    val verifier = Signature.getInstance("SHA256withECDSA")
    verifier.initVerify(keys.publicKey(KeyRole.APPROVAL))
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
    assertEquals("approval", request.headers.getValue("X-Roost-Key"))
}

@OptIn(ExperimentalCoroutinesApi::class)
class ApprovalsViewModelTest {
    private fun TestScope.useApprovalsTestMain() {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
    }

    @After
    fun resetApprovalsMainDispatcher() {
        Dispatchers.resetMain()
    }

    @Test
    fun watchRefreshesEvery15SecondsAndStopsAfterCancellation() = runTest {
        useApprovalsTestMain()
        val fixture = makeApprovalFixture()
        val watcher = launch { fixture.viewModel.watch() }
        runCurrent()
        assertEquals(1, fixture.transport.requests.size)
        assertEquals("/v1/decisions", fixture.transport.requests.single().path)

        advanceTimeBy(15_000)
        runCurrent()
        assertEquals(2, fixture.transport.requests.size)
        watcher.cancel()
        runCurrent()
        advanceTimeBy(60_000)
        runCurrent()
        assertEquals(2, fixture.transport.requests.size)
        fixture.viewModel.viewModelScope.cancel()
    }

    @Test
    fun approveAndRejectUseExactSignedDecisionBodies() = runTest {
        useApprovalsTestMain()
        val cases = listOf(
            Decision.APPROVE to "{\"decision\":\"approve\",\"sha256\":\"old-hash\"}",
            Decision.REJECT to "{\"decision\":\"reject\",\"sha256\":\"old-hash\"}"
        )
        cases.forEach { (decision, expectedBody) ->
            val fixture = makeApprovalFixture()
            fixture.viewModel.decide(question(), decision) { signature ->
                UnlockResult.Unlocked(signature)
            }
            advanceUntilIdle()

            val request = fixture.transport.requests.first()
            assertEquals("POST", request.method)
            assertEquals("/v1/decisions/order-1", request.path)
            assertEquals(expectedBody, request.body.decodeToString())
            assertApprovalSignature(request, fixture.keys)
            assertEquals("/v1/decisions", fixture.transport.requests.last().path)
            assertEquals(2, fixture.transport.requests.size)
            assertEquals(mapOf("order-1" to decision), fixture.viewModel.state.value.sent)
            assertEquals(null, fixture.viewModel.state.value.deciding)
            assertEquals(null, fixture.viewModel.state.value.error)
            fixture.viewModel.viewModelScope.cancel()
        }
    }

    @Test
    fun decisionDuringUnlockKeepsTheQuestionThatWasShown() = runTest {
        useApprovalsTestMain()
        val fixture = makeApprovalFixture()
        val oldQuestion = question()
        val newQuestion = question("order-2", "new-hash")
        fixture.transport.responses += ApiResult.Success(questionsBody(oldQuestion))
        fixture.transport.responses += ApiResult.Success(questionsBody(newQuestion))
        fixture.viewModel.refresh()
        advanceUntilIdle()
        val unlockStarted = CompletableDeferred<Unit>()
        val finishUnlock = CompletableDeferred<Unit>()

        fixture.viewModel.decide(oldQuestion, Decision.APPROVE) { signature ->
            unlockStarted.complete(Unit)
            finishUnlock.await()
            UnlockResult.Unlocked(signature)
        }
        runCurrent()
        unlockStarted.await()
        fixture.viewModel.refresh()
        advanceUntilIdle()
        assertEquals(listOf(newQuestion), fixture.viewModel.state.value.questions?.open)
        finishUnlock.complete(Unit)
        advanceUntilIdle()

        val post = fixture.transport.requests.single { it.method == "POST" }
        assertEquals("/v1/decisions/order-1", post.path)
        assertEquals(
            "{\"decision\":\"approve\",\"sha256\":\"old-hash\"}",
            post.body.decodeToString()
        )
        fixture.viewModel.viewModelScope.cancel()
    }

    @Test
    fun cancelledMissingKeyAndUnavailableUnlockDoNotSend() = runTest {
        useApprovalsTestMain()
        val cancelled = makeApprovalFixture()
        cancelled.viewModel.decide(question(), Decision.APPROVE) { _ -> UnlockResult.Cancelled }
        advanceUntilIdle()
        assertEquals(null, cancelled.viewModel.state.value.error)
        assertEquals(0, cancelled.transport.requests.size)

        val missing = makeApprovalFixture(withApprovalKey = false)
        var unlockCalls = 0
        missing.viewModel.decide(question(), Decision.APPROVE) { signature ->
            unlockCalls += 1
            UnlockResult.Unlocked(signature)
        }
        advanceUntilIdle()
        assertEquals(ApprovalError.NO_KEY, missing.viewModel.state.value.error)
        assertEquals(0, unlockCalls)
        assertEquals(0, missing.transport.requests.size)

        val unavailable = makeApprovalFixture()
        unavailable.viewModel.decide(question(), Decision.APPROVE) { _ -> UnlockResult.Unavailable }
        advanceUntilIdle()
        assertEquals(ApprovalError.UNLOCK_UNAVAILABLE, unavailable.viewModel.state.value.error)
        assertEquals(0, unavailable.transport.requests.size)
    }

    @Test
    fun refusalsAreNamedAndAnOutdatedQuestionIsReadAgainWithoutClearingTheError() = runTest {
        useApprovalsTestMain()
        val newQuestion = question("order-2", "new-hash")
        val cases = listOf(
            ApiResult.Offline to ApprovalError.OFFLINE,
            ApiResult.Refused(409, "question changed") to ApprovalError.CHANGED,
            ApiResult.Refused(409, "already decided") to ApprovalError.ALREADY_DECIDED,
            ApiResult.Refused(409, "expired") to ApprovalError.GONE,
            ApiResult.Refused(404, "not found") to ApprovalError.GONE,
            ApiResult.Refused(401, "") to ApprovalError.UNPAIRED,
            ApiResult.Refused(409, "busy") to ApprovalError.SERVER,
            ApiResult.Refused(500, "") to ApprovalError.SERVER
        )
        cases.forEach { (response, expectedError) ->
            val fixture = makeApprovalFixture()
            fixture.transport.responses += response
            fixture.transport.responses += ApiResult.Success(questionsBody(newQuestion))
            fixture.viewModel.decide(question(), Decision.APPROVE) { signature ->
                UnlockResult.Unlocked(signature)
            }
            advanceUntilIdle()

            assertEquals(expectedError, fixture.viewModel.state.value.error)
            val outdated = setOf(ApprovalError.CHANGED, ApprovalError.GONE, ApprovalError.ALREADY_DECIDED)
            val refreshes = if (expectedError in outdated) 1 else 0
            assertEquals(1 + refreshes, fixture.transport.requests.size)
            if (refreshes == 1) assertEquals(listOf(newQuestion), fixture.viewModel.state.value.questions?.open)
            assertEquals(null, fixture.viewModel.state.value.deciding)
            fixture.viewModel.viewModelScope.cancel()
        }
    }

    @Test
    fun secondDecisionWhileOneIsPendingDoesNotSend() = runTest {
        useApprovalsTestMain()
        val fixture = makeApprovalFixture()
        val pending = CompletableDeferred<ApiResult>()
        fixture.transport.pending = pending
        fixture.viewModel.decide(question(), Decision.APPROVE) { signature ->
            UnlockResult.Unlocked(signature)
        }
        runCurrent()
        fixture.viewModel.decide(question("order-2"), Decision.REJECT) { signature ->
            UnlockResult.Unlocked(signature)
        }
        runCurrent()
        assertEquals(1, fixture.transport.requests.size)
        assertEquals("order-1", fixture.viewModel.state.value.deciding)

        fixture.transport.pending = null
        pending.complete(ApiResult.Success("{}"))
        advanceUntilIdle()
        assertEquals(mapOf("order-1" to Decision.APPROVE), fixture.viewModel.state.value.sent)
        assertEquals(1, fixture.transport.requests.count { it.method == "POST" })
        fixture.viewModel.viewModelScope.cancel()
    }

    @Test
    fun refreshErrorsRetainTheLastGoodList() = runTest {
        useApprovalsTestMain()
        val cases = listOf(
            ApiResult.Offline to ApprovalError.OFFLINE,
            ApiResult.Refused(401, "") to ApprovalError.UNPAIRED,
            ApiResult.Refused(500, "") to ApprovalError.SERVER,
            ApiResult.Success("not JSON") to ApprovalError.SERVER
        )
        cases.forEach { (failure, expectedError) ->
            val fixture = makeApprovalFixture()
            fixture.transport.defaultResult = ApiResult.Success(questionsBody(question()))
            fixture.viewModel.refresh()
            advanceUntilIdle()
            fixture.transport.defaultResult = failure
            fixture.viewModel.refresh()
            advanceUntilIdle()

            assertEquals(expectedError, fixture.viewModel.state.value.error)
            assertEquals(listOf(question()), fixture.viewModel.state.value.questions?.open)
            assertEquals(false, fixture.viewModel.state.value.loading)
            fixture.viewModel.viewModelScope.cancel()
        }
    }

    @Test
    fun aStopAndANoteAreSignedWithTheApprovalKey() = runTest {
        useApprovalsTestMain()
        val fixture = makeApprovalFixture()
        val steer = SteerViewModel(fixture.client)
        steer.send("20270101-120000", SteerAction.NOTE, "  ") { UnlockResult.Unlocked(it) }
        advanceUntilIdle()
        assertEquals(0, fixture.transport.requests.size)

        steer.send("20270101-120000", SteerAction.STOP) { UnlockResult.Unlocked(it) }
        advanceUntilIdle()
        val request = fixture.transport.requests.single()
        assertEquals("/v1/steer", request.path)
        assertApprovalSignature(request, fixture.keys)
        assertEquals(SteerState.Sent("20270101-120000", SteerAction.STOP), steer.state.value)

        fixture.transport.responses += ApiResult.Refused(409, "not running")
        steer.send("20270101-120000", SteerAction.NOTE, "Use tables.") { UnlockResult.Unlocked(it) }
        advanceUntilIdle()
        assertEquals(SteerState.Failed(ApprovalError.NOT_RUNNING), steer.state.value)

        steer.send("20270101-120000", SteerAction.STOP) { UnlockResult.Cancelled }
        advanceUntilIdle()
        assertEquals(SteerState.Idle, steer.state.value)
        steer.viewModelScope.cancel()
        fixture.viewModel.viewModelScope.cancel()
    }
}
