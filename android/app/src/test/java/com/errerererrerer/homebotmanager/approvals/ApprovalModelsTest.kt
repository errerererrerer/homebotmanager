package com.errerererrerer.homebotmanager.approvals

import org.junit.Assert.assertEquals
import org.junit.Test

class ApprovalModelsTest {
    private val order = Order(
        id = "20261226-130859",
        plan = "plan-review.md",
        groups = listOf(
            OrderGroup("1", "First"),
            OrderGroup("2", "Caf\u00e9 menu")
        ),
        summary = listOf("one", "two"),
        planSha256 = "abc123"
    )
    private val fullBody =
        "{\"id\":\"20261226-130859\",\"plan\":\"plan-review.md\"," +
            "\"groups\":[{\"id\":\"1\",\"title\":\"First\"}," +
            "{\"id\":\"2\",\"title\":\"Caf\\u00e9 menu\"}]," +
            "\"summary\":[\"one\",\"two\"],\"plan_sha256\":\"abc123\"}"

    @Test
    fun parsesFullOrderWithAccentedTitleAndEmptyList() {
        assertEquals(listOf(order), parseOrders("[$fullBody]"))
        assertEquals(emptyList<Order>(), parseOrders("[]"))
    }

    @Test
    fun rejectsMissingHashInvalidIdAndNonJson() {
        assertEquals(
            null,
            parseOrders("[{\"id\":\"20261226-130859\",\"plan\":\"plan-review.md\",\"groups\":[],\"summary\":[]}]")
        )
        assertEquals(null, parseOrders(fullBody.replace("20261226-130859", "bad/id").let { "[$it]" }))
        assertEquals(null, parseOrders("not JSON"))
    }

    @Test
    fun decisionBodyHasExactlyFourFieldsAndOrderedGroupIds() {
        assertEquals(
            "{\"decision\":\"approve\",\"plan\":\"plan-review.md\",\"groups\":[\"1\",\"2\"],\"plan_sha256\":\"abc123\"}",
            decisionBody(order, Decision.APPROVE)
        )
        assertEquals(
            "{\"decision\":\"reject\",\"plan\":\"plan-review.md\",\"groups\":[\"1\",\"2\"],\"plan_sha256\":\"abc123\"}",
            decisionBody(order, Decision.REJECT)
        )
    }
}
