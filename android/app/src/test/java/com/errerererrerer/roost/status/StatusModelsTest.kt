package com.errerererrerer.roost.status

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

    private val planProgressJson = """
        {
          "mode": "first",
          "services": {"first.service": "active"},
          "models": [{"id": "first", "label": "first", "state": "active"}],
          "bots": [],
          "queue_held": true,
          "group_running": true,
          "plan_progress": {
            "order": {
              "id": "20261231-040000",
              "plan": "plan-x.md",
              "state": "running",
              "groups": [
                {
                  "id": "35b",
                  "title": "Coder",
                  "state": "running",
                  "step": "review",
                  "round": 2,
                  "elapsed_seconds": 720,
                  "unknown_group_key": "ignored"
                }
              ],
              "unknown_order_key": "ignored"
            },
            "waiting": [
              {"id": "20261231-050000", "plan": "plan-y.md", "reason": "approval", "unknown_waiting_key": true}
            ],
            "unknown_progress_key": "ignored"
          },
          "unknown_status_key": "ignored"
        }
    """.trimIndent()
    private val waitingOnlyJson = "{\"mode\":\"mixed\",\"bots\":[],\"queue_held\":false,\"group_running\":null,\"plan_progress\":{\"order\":null,\"waiting\":[{\"id\":\"20261231-050000\",\"plan\":\"plan-y.md\",\"reason\":\"queue\"}]}}"
    private val nullGroupJson = "{\"mode\":\"mixed\",\"bots\":[],\"queue_held\":false,\"group_running\":false,\"plan_progress\":{\"order\":{\"id\":\"20261231-040000\",\"plan\":\"plan-x.md\",\"state\":null,\"expected_end\":null,\"groups\":[{\"id\":\"35b\",\"title\":\"Coder\",\"state\":null,\"step\":null,\"round\":null,\"elapsed_seconds\":null,\"estimated_seconds\":null}]},\"waiting\":[]}}"

    private val expectedPlanProgress = PlanProgress(
        order = PlanOrder(
            id = "20261231-040000",
            plan = "plan-x.md",
            state = "running",
            groups = listOf(
                PlanGroup(
                    id = "35b",
                    title = "Coder",
                    state = "running",
                    step = "review",
                    round = 2,
                    elapsedSeconds = 720
                )
            )
        ),
        waiting = listOf(
            WaitingOrder(id = "20261231-050000", plan = "plan-y.md", reason = "approval")
        )
    )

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
    fun parsesPlanProgressAndModelStateWithUnknownKeys() {
        val status = requireNotNull(parseStatus(planProgressJson))

        assertEquals(expectedPlanProgress, status.planProgress)
        assertEquals(listOf(ModelInfo("first", "first", "active")), status.models)
    }

    @Test
    fun olderResponseKeepsPlanProgressAndModelStateDefaults() {
        val status = requireNotNull(parseStatus(extendedStatusJson))

        assertEquals(null, status.planProgress)
        assertEquals(listOf(ModelInfo("custom", "Custom")), status.models)
    }

    @Test
    fun parsesWaitingOrderWhenOrderIsNull() {
        val status = requireNotNull(parseStatus(waitingOnlyJson))

        assertEquals(
            PlanProgress(
                waiting = listOf(
                    WaitingOrder(id = "20261231-050000", plan = "plan-y.md", reason = "queue")
                )
            ),
            status.planProgress
        )
    }

    @Test
    fun parsesNullableGroupFields() {
        val status = requireNotNull(parseStatus(nullGroupJson))

        assertEquals(
            PlanProgress(
                order = PlanOrder(
                    id = "20261231-040000",
                    plan = "plan-x.md",
                    state = null,
                    groups = listOf(
                        PlanGroup(
                            id = "35b",
                            title = "Coder",
                            state = null,
                            step = null,
                            round = null,
                            elapsedSeconds = null
                        )
                    )
                )
            ),
            status.planProgress
        )
        val parsedOrder = requireNotNull(status.planProgress?.order)
        assertEquals(null, parsedOrder.expectedEnd)
        assertEquals(null, parsedOrder.groups.single().estimatedSeconds)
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
    fun parsesNewOptionalStatusAndPlanFields() {
        val body = """
            {
              "mode": "mistral",
              "bots": [],
              "queue_held": false,
              "group_running": true,
              "request_time": 1767323045,
              "plan_progress": {
                "order": {
                  "id": "20261231-040000",
                  "plan": "plan-x.md",
                  "state": "running",
                  "name": "Quarterly report",
                  "started": 1767323045,
                  "expected_end": 1767323700.5,
                  "groups": [
                    {
                      "id": "35b",
                      "title": "Coder",
                      "state": "running",
                      "started": 1767323100,
                      "ended": 1767323200,
                      "duration_seconds": 100,
                      "estimated_seconds": 840.5,
                      "unknown_group_key": "ignored"
                    }
                  ],
                  "unknown_order_key": "ignored"
                },
                "waiting": [
                  {
                    "id": "20261231-050000",
                    "plan": "plan-y.md",
                    "reason": "approval",
                    "name": "Waiting report",
                    "started": 1767323300,
                    "unknown_waiting_key": true
                  }
                ],
                "unknown_progress_key": "ignored"
              },
              "unknown_status_key": "ignored"
            }
        """.trimIndent()

        val status = requireNotNull(parseStatus(body))
        val progress = requireNotNull(status.planProgress)
        val order = requireNotNull(progress.order)
        val group = order.groups.single()
        val waiting = progress.waiting.single()

        assertEquals(1767323045L, status.requestTime)
        assertEquals("Quarterly report", order.name)
        assertEquals(1767323045L, order.started)
        assertEquals(1767323100L, group.started)
        assertEquals(1767323200L, group.ended)
        assertEquals(100L, group.durationSeconds)
        assertEquals(840.5, group.estimatedSeconds)
        assertEquals(1767323700.5, order.expectedEnd)
        assertEquals("Waiting report", waiting.name)
        assertEquals(1767323300L, waiting.started)
    }

    @Test
    fun oldResponseDefaultsAllNewOptionalFieldsToNull() {
        val status = requireNotNull(parseStatus(planProgressJson))
        val progress = requireNotNull(status.planProgress)
        val order = requireNotNull(progress.order)
        val group = order.groups.single()
        val waiting = progress.waiting.single()

        assertEquals(null, status.requestTime)
        assertEquals(null, order.name)
        assertEquals(null, order.started)
        assertEquals(null, group.started)
        assertEquals(null, group.ended)
        assertEquals(null, group.durationSeconds)
        assertEquals(null, group.estimatedSeconds)
        assertEquals(null, order.expectedEnd)
        assertEquals(null, waiting.name)
        assertEquals(null, waiting.started)
    }

    @Test
    fun existingPositionalConstructorsKeepNewFieldDefaults() {
        val status = ServerStatus("mistral", emptyList(), false, false)
        val order = PlanOrder("20261231-040000", "plan-x.md")
        val group = PlanGroup("35b", "Coder")
        val waiting = WaitingOrder("20261231-050000", "plan-y.md", "queue")

        assertEquals(null, status.requestTime)
        assertEquals(null, order.name)
        assertEquals(null, order.started)
        assertEquals(null, group.started)
        assertEquals(null, group.ended)
        assertEquals(null, group.durationSeconds)
        assertEquals(null, group.estimatedSeconds)
        assertEquals(null, order.expectedEnd)
        assertEquals(null, waiting.name)
        assertEquals(null, waiting.started)
    }

    @Test
    fun parsesModelProgramAndLoadedValues() {
        val body = extendedStatusJson.replace(
            "\"id\":\"custom\",\"label\":\"Custom\"",
            "\"id\":\"custom\",\"label\":\"Custom\",\"state\":\"active\",\"program\":\"Ollama\",\"loaded\":true"
        )
        assertEquals(
            listOf(ModelInfo("custom", "Custom", "active", "Ollama", true)),
            requireNotNull(parseStatus(body)).models
        )
        assertEquals(
            listOf(ModelInfo("custom", "Custom", "active", "Ollama", false)),
            requireNotNull(parseStatus(body.replace("\"loaded\":true", "\"loaded\":false"))).models
        )
        assertEquals(
            listOf(ModelInfo("custom", "Custom", "active", "Ollama")),
            requireNotNull(parseStatus(body.replace("\"loaded\":true", "\"loaded\":null"))).models
        )
    }

    @Test
    fun oldModelResponseKeepsStateAndNullsNewFields() {
        val model = requireNotNull(parseStatus(planProgressJson)).models.single()

        assertEquals(ModelInfo("first", "first", "active"), model)
        assertEquals(null, model.program)
        assertEquals(null, model.loaded)
    }

    @Test
    fun modelDisplayStateUsesLoadedBeforeStateFallback() {
        val states = listOf("active", "inactive", "unknown", "future-state", null)
        val fallback = listOf(
            ModelDisplayState.ACTIVE,
            ModelDisplayState.INACTIVE,
            ModelDisplayState.UNKNOWN,
            ModelDisplayState.UNKNOWN,
            ModelDisplayState.NONE
        )

        states.forEachIndexed { index, state ->
            assertEquals(
                ModelDisplayState.IN_MEMORY,
                modelDisplayState(ModelInfo("id", "label", state, loaded = true))
            )
            assertEquals(
                ModelDisplayState.ON_DISK,
                modelDisplayState(ModelInfo("id", "label", state, loaded = false))
            )
            assertEquals(
                fallback[index],
                modelDisplayState(ModelInfo("id", "label", state, loaded = null))
            )
        }
    }

    @Test
    fun modelProgramAndUsedByBotsHandlePresentationInputs() {
        assertEquals(null, modelProgram(ModelInfo("id", "label")))
        assertEquals(null, modelProgram(ModelInfo("id", "label", program = "")))
        assertEquals(null, modelProgram(ModelInfo("id", "label", program = "   ")))
        val model = ModelInfo("custom", "Custom", program = "Ollama")

        assertEquals("Ollama", modelProgram(model))
        assertEquals(true, modelUsedByBots("custom", model))
        assertEquals(false, modelUsedByBots("other", model))
        assertEquals(false, modelUsedByBots("mixed", model))
    }

    @Test
    fun rejectsMissingRequiredFieldAndNonJson() {
        val withoutMode = fullStatusJson.replace("\"mode\": \"mistral\",", "")

        assertEquals(null, parseStatus(withoutMode))
        assertEquals(null, parseStatus("not JSON"))
    }
}
