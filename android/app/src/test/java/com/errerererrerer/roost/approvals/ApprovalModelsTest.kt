package com.errerererrerer.roost.approvals

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Test

class ApprovalModelsTest {
    private val body = """
        {"open":[{"id":"order-20270101-120000","kind":"order","bot":"bot-planner","title":"Caf\u00e9 menu",
          "fields":[{"name":"plan","value":"plan-menu.md","note":""},{"name":"group","value":"1","note":"First"}],
          "warning":"Look","text":"# Plan","format":"plain","asked_at":1798800000,"expires_at":1798886400,
          "sha256":"abc123","future":true}],
         "recent":[{"id":"change-20270101-110000","title":"Change of bot-coder/SOUL.md","bot":"bot-admin",
          "decision":"reject","by":"pc","words":"","at":1798796400}]}
    """.trimIndent()

    @Test
    fun parsesOpenAndEndedQuestions() {
        val questions = parseQuestions(body)
        assertNotNull(questions)
        val question = questions!!.open.single()
        assertEquals("Caf\u00e9 menu", question.title)
        assertEquals(listOf(QuestionField("plan", "plan-menu.md"), QuestionField("group", "1", "First")), question.fields)
        assertEquals(1798800000L, question.askedAt)
        assertEquals("abc123", question.sha256)
        assertEquals("reject", questions.recent.single().decision)
        assertEquals(Questions(emptyList()), parseQuestions("{\"open\":[],\"recent\":[]}"))
    }

    @Test
    fun rejectsMissingHashInvalidIdAndNonJson() {
        assertEquals(null, parseQuestions("{\"open\":[{\"id\":\"order-1\",\"title\":\"x\"}]}"))
        assertEquals(null, parseQuestions(body.replace("order-20270101-120000", "bad/id")))
        assertEquals(null, parseQuestions("[]"))
        assertEquals(null, parseQuestions("not JSON"))
    }

    @Test
    fun decisionBodyHasTheAnswerAndTheHash() {
        val question = Question(id = "order-1", title = "x", sha256 = "abc123")
        assertEquals("{\"decision\":\"approve\",\"sha256\":\"abc123\"}", decisionBody(question, Decision.APPROVE))
        assertEquals("{\"decision\":\"reject\",\"sha256\":\"abc123\"}", decisionBody(question, Decision.REJECT))
    }

    @Test
    fun linesOfADifferenceHaveKindsAndAPlanHasNone() {
        val lines = listOf("--- a/file", "+++ b/file", "@@ -1 +1 @@", "-old", "+new", " same")
        assertEquals(
            listOf(
                TextLineKind.HEADER,
                TextLineKind.HEADER,
                TextLineKind.HEADER,
                TextLineKind.REMOVED,
                TextLineKind.ADDED,
                TextLineKind.PLAIN
            ),
            lines.map { textLineKind(it, "diff") }
        )
        assertEquals(List(6) { TextLineKind.PLAIN }, lines.map { textLineKind(it, "plain") })
    }

    @Test
    fun everyKnownFieldHasALabelAndAnUnknownOneHasNone() {
        listOf("repo", "plan", "group", "left_out", "file", "reason", "restart").forEach {
            assertNotNull(it, fieldLabel(it))
        }
        assertEquals(null, fieldLabel("future"))
        assertEquals(null, decisionPlaceText("time"))
        assertNotNull(decisionPlaceText("telegram"))
    }

    @Test
    fun steerBodyTrimsTheNoteAndAStopHasNoText() {
        assertEquals(
            "{\"order\":\"20270101-120000\",\"action\":\"note\",\"text\":\"Use tables.\"}",
            steerBody("20270101-120000", SteerAction.NOTE, " Use tables.\n")
        )
        assertEquals(
            "{\"order\":\"20270101-120000\",\"action\":\"stop\",\"text\":\"\"}",
            steerBody("20270101-120000", SteerAction.STOP, "ignored")
        )
    }
}
