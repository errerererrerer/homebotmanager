package com.errerererrerer.roost.approvals

import com.errerererrerer.roost.R
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** One labelled fact of a question, such as the plan, a group or the reason of a change. */
@Serializable
data class QuestionField(
    val name: String,
    val value: String,
    val note: String = ""
)

/** Something that waits for the decision of the owner. */
@Serializable
data class Question(
    val id: String,
    val title: String,
    val sha256: String,
    val kind: String = "",
    val bot: String = "",
    val fields: List<QuestionField> = emptyList(),
    val warning: String = "",
    val text: String = "",
    val format: String = "plain",
    @SerialName("asked_at") val askedAt: Long = 0L,
    @SerialName("expires_at") val expiresAt: Long = 0L
)

/** A question that has ended, and how. */
@Serializable
data class DecidedQuestion(
    val id: String,
    val title: String,
    val decision: String,
    val by: String,
    val at: Long,
    val words: String = ""
)

@Serializable
data class Questions(
    val open: List<Question>,
    val recent: List<DecidedQuestion> = emptyList()
)

enum class Decision(val wireName: String) {
    APPROVE("approve"),
    REJECT("reject")
}

/** What a line of a shown difference is. */
enum class TextLineKind { PLAIN, HEADER, ADDED, REMOVED }

private val questionsJson = Json { ignoreUnknownKeys = true }
private val questionIdPattern = Regex("[A-Za-z0-9._-]+")

fun parseQuestions(body: String): Questions? = try {
    val questions = questionsJson.decodeFromString(Questions.serializer(), body)
    if (questions.open.any { !questionIdPattern.matches(it.id) }) null else questions
} catch (_: IllegalArgumentException) {
    null
}

/** The body that the phone signs: the answer and the hash of everything that was shown. */
fun decisionBody(question: Question, decision: Decision): String = JsonObject(
    mapOf(
        "decision" to JsonPrimitive(decision.wireName),
        "sha256" to JsonPrimitive(question.sha256)
    )
).toString()

fun textLineKind(line: String, format: String): TextLineKind = when {
    format != "diff" -> TextLineKind.PLAIN
    line.startsWith("@@") || line.startsWith("--- ") || line.startsWith("+++ ") -> TextLineKind.HEADER
    line.startsWith("+") -> TextLineKind.ADDED
    line.startsWith("-") -> TextLineKind.REMOVED
    else -> TextLineKind.PLAIN
}

/** The label of a field, or null for a name that this version does not know; then the name itself is shown. */
fun fieldLabel(name: String): Int? = when (name) {
    "repo" -> R.string.decision_field_repo
    "plan" -> R.string.decision_field_plan
    "group" -> R.string.decision_field_group
    "left_out" -> R.string.decision_field_left_out
    "file" -> R.string.decision_field_file
    "reason" -> R.string.decision_field_reason
    "restart" -> R.string.decision_field_restart
    else -> null
}

fun decisionResultText(decision: String): Int = when (decision) {
    "approve" -> R.string.decision_result_approve
    "reject" -> R.string.decision_result_reject
    "expired" -> R.string.decision_result_expired
    else -> R.string.decision_result_withdrawn
}

/** Where the decision was made, or null when nobody made it. */
fun decisionPlaceText(by: String): Int? = when (by) {
    "phone" -> R.string.decision_by_phone
    "pc" -> R.string.decision_by_pc
    "telegram" -> R.string.decision_by_telegram
    else -> null
}
