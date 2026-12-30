package com.errerererrerer.homebotmanager.status

import org.junit.Assert.assertEquals
import org.junit.Test

class StatusModelsTest {
    private val fullStatusJson = """
        {
          "mode": "mistral",
          "services": {
            "mistral-server": "active",
            "qwen-server": "inactive"
          },
          "bots": [
            {"name": "bot-planner", "state": "running", "tasks": 2},
            {"name": "bot-coder", "state": "running", "tasks": 1},
            {"name": "bot-reviewer", "state": "stopped", "tasks": null},
            {"name": "bot-admin", "state": "unresponsive", "tasks": null},
            {"name": "bot-assistant", "state": "running", "tasks": 0}
          ],
          "queue_held": true,
          "group_running": null,
          "unknown_field": "ignored"
        }
    """.trimIndent()

    private val extendedStatusJson = "{\"mode\":\"custom\",\"services\":{\"custom.service\":\"active\"},\"models\":[{\"id\":\"custom\",\"label\":\"Custom\"}],\"bots\":[{\"name\":\"bot-one\",\"state\":\"running\",\"tasks\":1,\"label\":\"One\"}],\"queue_held\":false,\"group_running\":false,\"approvals\":true}"
    private val extendedStatusJsonApprovalsDisabled = "{\"mode\":\"custom\",\"services\":{\"custom.service\":\"active\"},\"models\":[{\"id\":\"custom\",\"label\":\"Custom\"}],\"bots\":[{\"name\":\"bot-one\",\"state\":\"running\",\"tasks\":1,\"label\":\"One\"}],\"queue_held\":false,\"group_running\":null,\"approvals\":false}"

    private val expectedStatus = ServerStatus(
        mode = "mistral",
        bots = listOf(
            BotInfo("bot-planner", "running", 2),
            BotInfo("bot-coder", "running", 1),
            BotInfo("bot-reviewer", "stopped", null),
            BotInfo("bot-admin", "unresponsive", null),
            BotInfo("bot-assistant", "running", 0)
        ),
        queueHeld = true,
        groupRunning = null
    )

    @Test
    fun parsesCompleteResponseAndIgnoresUnknownFields() {
        assertEquals(expectedStatus, parseStatus(fullStatusJson))
    }

    @Test
    fun preservesUnknownModeAndStateText() {
        val body = fullStatusJson
            .replace("\"mode\": \"mistral\"", "\"mode\": \"future-mode\"")
            .replace("\"state\": \"running\"", "\"state\": \"future-state\"")

        val parsed = parseStatus(body)

        assertEquals("future-mode", parsed?.mode)
        assertEquals("future-state", parsed?.bots?.first()?.state)
    }

    @Test
    fun parsesLabelsModelsAndApprovalsFromServerResponse() {
        assertEquals(
            ServerStatus(
                mode = "custom",
                bots = listOf(BotInfo("bot-one", "running", 1, label = "One")),
                queueHeld = false,
                groupRunning = false,
                models = listOf(ModelInfo("custom", "Custom")),
                approvals = true
            ),
            parseStatus(extendedStatusJson)
        )

        val disabled = parseStatus(extendedStatusJsonApprovalsDisabled)
        assertEquals(false, disabled?.approvals)
        assertEquals(null, disabled?.groupRunning)
        assertEquals(listOf(ModelInfo("custom", "Custom")), disabled?.models)
    }

    @Test
    fun olderResponseKeepsNewFieldDefaults() {
        val parsed = parseStatus(fullStatusJson)

        assertEquals(emptyList<ModelInfo>(), parsed?.models)
        assertEquals(true, parsed?.approvals)
        assertEquals(null, parsed?.bots?.first()?.label)
    }

    @Test
    fun botEntriesUseLabelsFilterInvalidNamesAndRemoveDuplicates() {
        val status = ServerStatus(
            mode = "mistral",
            bots = listOf(
                BotInfo("bot-one", "running", null, label = "One"),
                BotInfo("bot-two", "running", null, label = ""),
                BotInfo("bot-one", "running", null, label = "Duplicate"),
                BotInfo("Bad", "running", null),
                BotInfo("bad.name", "running", null),
                BotInfo("bot_three", "running", null),
                BotInfo("a".repeat(64), "running", null),
                BotInfo("a".repeat(65), "running", null)
            ),
            queueHeld = false,
            groupRunning = null
        )

        assertEquals(
            listOf(
                BotEntry("bot-one", "One"),
                BotEntry("bot-two", "bot-two"),
                BotEntry("bot_three", "bot_three"),
                BotEntry("a".repeat(64), "a".repeat(64))
            ),
            status.botEntries()
        )
    }

    @Test
    fun parsesOptionalPhotosCapability() {
        val withPhotos = extendedStatusJson.replace(
            "\"approvals\":true",
            "\"approvals\":true,\"photos\":true"
        )
        val withoutPhotos = extendedStatusJson.replace(
            "\"approvals\":true",
            "\"approvals\":true,\"photos\":false"
        )

        assertEquals(true, requireNotNull(parseStatus(withPhotos)).photos)
        assertEquals(false, requireNotNull(parseStatus(withoutPhotos)).photos)
        assertEquals(null, requireNotNull(parseStatus(extendedStatusJson)).photos)
    }

    @Test
    fun rejectsMissingRequiredFieldAndNonJson() {
        val withoutMode = fullStatusJson.replace("\"mode\": \"mistral\",", "")

        assertEquals(null, parseStatus(withoutMode))
        assertEquals(null, parseStatus("not JSON"))
    }
}
