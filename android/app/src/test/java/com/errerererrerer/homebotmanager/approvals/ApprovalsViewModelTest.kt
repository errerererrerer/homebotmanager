package com.errerererrerer.homebotmanager.approvals

import androidx.lifecycle.viewModelScope
import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.http.SignedClient
import com.errerererrerer.homebotmanager.http.Transport
import com.errerererrerer.homebotmanager.security.FakeSigningKeys
import com.errerererrerer.homebotmanager.security.KeyRole
import com.errerererrerer.homebotmanager.security.RequestSigner
import com.errerererrerer.homebotmanager.security.UnlockResult
import com.errerererrerer.homebotmanager.security.canonicalRequest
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
    var defaultResult: ApiResult = ApiResult.Success("[]")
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
    return ApprovalFixture(ApprovalsViewModel(client), transport, keys)
}

private fun approvalOrder(id: String = "order-1", hash: String = "old-hash") = Order(
    id = id,
    plan = "plan-review.md",
    groups = listOf(OrderGroup("1", "First"), OrderGroup("2", "Second")),
    summary = listOf("summary"),
    planSha256 = hash
)

private fun ordersBody(order: Order): String =
    "[{\"id\":\"${order.id}\",\"plan\":\"${order.plan}\"," +
        "\"groups\":[{\"id\":\"1\",\"title\":\"First\"},{\"id\":\"2\",\"title\":\"Second\"}]," +
        "\"summary\":[\"summary\"],\"plan_sha256\":\"${order.planSha256}\"}]"

private fun assertApprovalSignature(request: ApprovalTestRequest, keys: FakeSigningKeys) {
    val verifier = Signature.getInstance("SHA256withECDSA")
    verifier.initVerify(keys.publicKey(KeyRole.APPROVAL))
    verifier.update(
        canonicalRequest(
            request.method,
            request.path,
            request.headers.getValue("X-HomeBotManager-Time").toLong(),
            request.headers.getValue("X-HomeBotManager-Nonce"),
            request.body
        )
    )
    val signature = Base64.getDecoder().decode(request.headers.getValue("X-HomeBotManager-Signature"))
    assertEquals(true, verifier.verify(signature))
    assertEquals("approval", request.headers.getValue("X-HomeBotManager-Key"))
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
        assertEquals("/v1/approvals", fixture.transport.requests.single().path)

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
            Decision.APPROVE to "{\"decision\":\"approve\",\"plan\":\"plan-review.md\",\"groups\":[\"1\",\"2\"],\"plan_sha256\":\"old-hash\"}",
            Decision.REJECT to "{\"decision\":\"reject\",\"plan\":\"plan-review.md\",\"groups\":[\"1\",\"2\"],\"plan_sha256\":\"old-hash\"}"
        )
        cases.forEach { (decision, expectedBody) ->
            val fixture = makeApprovalFixture()
            fixture.transport.defaultResult = ApiResult.Success("{}")
            fixture.viewModel.decide(approvalOrder(), decision) { signature ->
                UnlockResult.Unlocked(signature)
            }
            advanceUntilIdle()

            val request = fixture.transport.requests.single()
            assertEquals("POST", request.method)
            assertEquals("/v1/approvals/order-1", request.path)
            assertEquals(expectedBody, request.body.decodeToString())
            assertApprovalSignature(request, fixture.keys)
            assertEquals(mapOf("order-1" to decision), fixture.viewModel.state.value.sent)
            assertEquals(null, fixture.viewModel.state.value.deciding)
            fixture.viewModel.viewModelScope.cancel()
        }
    }

    @Test
    fun decisionDuringUnlockKeepsOriginalOrderSnapshot() = runTest {
        useApprovalsTestMain()
        val fixture = makeApprovalFixture()
        val oldOrder = approvalOrder()
        val newOrder = approvalOrder("order-2", "new-hash")
        fixture.transport.responses += ApiResult.Success(ordersBody(oldOrder))
        fixture.transport.responses += ApiResult.Success(ordersBody(newOrder))
        fixture.transport.defaultResult = ApiResult.Success("{}")
        fixture.viewModel.refresh()
        advanceUntilIdle()
        val unlockStarted = CompletableDeferred<Unit>()
        val finishUnlock = CompletableDeferred<Unit>()

        fixture.viewModel.decide(oldOrder, Decision.APPROVE) { signature ->
            unlockStarted.complete(Unit)
            finishUnlock.await()
            UnlockResult.Unlocked(signature)
        }
        runCurrent()
        unlockStarted.await()
        fixture.viewModel.refresh()
        advanceUntilIdle()
        assertEquals(listOf(newOrder), fixture.viewModel.state.value.orders)
        finishUnlock.complete(Unit)
        advanceUntilIdle()

        val post = fixture.transport.requests.last()
        assertEquals("/v1/approvals/order-1", post.path)
        assertEquals(
            "{\"decision\":\"approve\",\"plan\":\"plan-review.md\",\"groups\":[\"1\",\"2\"],\"plan_sha256\":\"old-hash\"}",
            post.body.decodeToString()
        )
        fixture.viewModel.viewModelScope.cancel()
    }

    @Test
    fun cancelledMissingKeyAndUnavailableUnlockDoNotSend() = runTest {
        useApprovalsTestMain()
        val cancelled = makeApprovalFixture()
        cancelled.viewModel.decide(approvalOrder(), Decision.APPROVE) { _ -> UnlockResult.Cancelled }
        advanceUntilIdle()
        assertEquals(null, cancelled.viewModel.state.value.error)
        assertEquals(0, cancelled.transport.requests.size)

        val missing = makeApprovalFixture(withApprovalKey = false)
        var unlockCalls = 0
        missing.viewModel.decide(approvalOrder(), Decision.APPROVE) { signature ->
            unlockCalls += 1
            UnlockResult.Unlocked(signature)
        }
        advanceUntilIdle()
        assertEquals(ApprovalError.NO_KEY, missing.viewModel.state.value.error)
        assertEquals(0, unlockCalls)
        assertEquals(0, missing.transport.requests.size)

        val unavailable = makeApprovalFixture()
        unavailable.viewModel.decide(approvalOrder(), Decision.APPROVE) { _ -> UnlockResult.Unavailable }
        advanceUntilIdle()
        assertEquals(ApprovalError.UNLOCK_UNAVAILABLE, unavailable.viewModel.state.value.error)
        assertEquals(0, unavailable.transport.requests.size)
    }

    @Test
    fun decisionRefusalsMapAndChangedOrGoneRefreshWithoutClearingError() = runTest {
        useApprovalsTestMain()
        val newOrder = approvalOrder("order-2", "new-hash")
        val cases = listOf(
            ApiResult.Offline to ApprovalError.OFFLINE,
            ApiResult.Refused(409, "order changed") to ApprovalError.CHANGED,
            ApiResult.Refused(409, "already decided") to ApprovalError.ALREADY_DECIDED,
            ApiResult.Refused(409, "not waiting") to ApprovalError.GONE,
            ApiResult.Refused(404, "not found") to ApprovalError.GONE,
            ApiResult.Refused(401, "") to ApprovalError.UNPAIRED,
            ApiResult.Refused(409, "busy") to ApprovalError.SERVER,
            ApiResult.Refused(500, "") to ApprovalError.SERVER
        )
        cases.forEach { (response, expectedError) ->
            val fixture = makeApprovalFixture()
            fixture.transport.responses += response
            fixture.transport.responses += ApiResult.Success(ordersBody(newOrder))
            fixture.transport.defaultResult = ApiResult.Success("{}")
            fixture.viewModel.decide(approvalOrder(), Decision.APPROVE) { signature ->
                UnlockResult.Unlocked(signature)
            }
            advanceUntilIdle()

            assertEquals(expectedError, fixture.viewModel.state.value.error)
            val refreshes = if (expectedError == ApprovalError.CHANGED || expectedError == ApprovalError.GONE) 1 else 0
            assertEquals(1 + refreshes, fixture.transport.requests.size)
            if (refreshes == 1) assertEquals(listOf(newOrder), fixture.viewModel.state.value.orders)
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
        fixture.transport.defaultResult = ApiResult.Success("{}")
        fixture.viewModel.decide(approvalOrder(), Decision.APPROVE) { signature ->
            UnlockResult.Unlocked(signature)
        }
        runCurrent()
        fixture.viewModel.decide(approvalOrder("order-2"), Decision.REJECT) { signature ->
            UnlockResult.Unlocked(signature)
        }
        runCurrent()
        assertEquals(1, fixture.transport.requests.size)
        assertEquals("order-1", fixture.viewModel.state.value.deciding)

        pending.complete(ApiResult.Success("{}"))
        advanceUntilIdle()
        assertEquals(mapOf("order-1" to Decision.APPROVE), fixture.viewModel.state.value.sent)
        assertEquals(1, fixture.transport.requests.size)
        fixture.viewModel.viewModelScope.cancel()
    }

    @Test
    fun refreshErrorsRetainLastGoodOrders() = runTest {
        useApprovalsTestMain()
        val cases = listOf(
            ApiResult.Offline to ApprovalError.OFFLINE,
            ApiResult.Refused(401, "") to ApprovalError.UNPAIRED,
            ApiResult.Refused(500, "") to ApprovalError.SERVER,
            ApiResult.Success("not JSON") to ApprovalError.SERVER
        )
        cases.forEach { (failure, expectedError) ->
            val fixture = makeApprovalFixture()
            fixture.transport.defaultResult = ApiResult.Success(ordersBody(approvalOrder()))
            fixture.viewModel.refresh()
            advanceUntilIdle()
            fixture.transport.defaultResult = failure
            fixture.viewModel.refresh()
            advanceUntilIdle()

            assertEquals(expectedError, fixture.viewModel.state.value.error)
            assertEquals(listOf(approvalOrder()), fixture.viewModel.state.value.orders)
            assertEquals(false, fixture.viewModel.state.value.loading)
            fixture.viewModel.viewModelScope.cancel()
        }
    }
}
