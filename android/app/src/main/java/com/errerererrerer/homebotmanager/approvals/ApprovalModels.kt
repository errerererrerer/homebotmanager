package com.errerererrerer.homebotmanager.approvals

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

@Serializable
data class OrderGroup(
    val id: String,
    val title: String
)

@Serializable
data class Order(
    val id: String,
    val plan: String,
    val groups: List<OrderGroup>,
    val summary: List<String>,
    @SerialName("plan_sha256") val planSha256: String
)

enum class Decision(val wireName: String) {
    APPROVE("approve"),
    REJECT("reject")
}

private val ordersJson = Json { ignoreUnknownKeys = true }
private val orderIdPattern = Regex("[A-Za-z0-9._-]+")

fun parseOrders(body: String): List<Order>? = try {
    val orders = ordersJson.decodeFromString(ListSerializer(Order.serializer()), body)
    if (orders.any { !orderIdPattern.matches(it.id) }) null else orders
} catch (_: IllegalArgumentException) {
    null
}

fun decisionBody(order: Order, decision: Decision): String = JsonObject(
    mapOf(
        "decision" to JsonPrimitive(decision.wireName),
        "plan" to JsonPrimitive(order.plan),
        "groups" to JsonArray(order.groups.map { JsonPrimitive(it.id) }),
        "plan_sha256" to JsonPrimitive(order.planSha256)
    )
).toString()
