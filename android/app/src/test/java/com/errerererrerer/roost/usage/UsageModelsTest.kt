package com.errerererrerer.roost.usage

import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Test

class UsageModelsTest {
    private val fullUsageJson = """
        {
          "tokens": {
            "today": [
              {"bot": "bot-planner", "input": 10, "output": 20, "cached": 3},
              {"bot": "bot-coder", "input": null, "output": null, "cached": null}
            ],
            "week": [
              {"bot": "bot-planner", "input": 30, "output": 40, "cached": 5}
            ],
            "month": [
              {"bot": "bot-planner", "input": 50, "output": 60, "cached": 7}
            ]
          },
          "cpu": {
            "percent": 50,
            "cores": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27],
            "watts": 12.5,
            "unknown_field": "ignored"
          },
          "memory": {"used_mb": 12000, "total_mb": 16000},
          "gpu": {
            "name": "Test GPU",
            "percent": 95.0,
            "memory_used_mb": 1024.0,
            "memory_total_mb": 24564.0,
            "watts": 250.5,
            "limit_watts": 450.0,
            "temperature_c": 72.0
          },
          "plug": {"watts": 183.4},
          "cpu_temperature_c": 61.5,
          "unknown_field": "ignored"
        }
    """.trimIndent()

    private val expectedUsage = Usage(
        tokens = TokenTable(
            today = listOf(
                BotTokens("bot-planner", 10, 20, 3),
                BotTokens("bot-coder", null, null, null)
            ),
            week = listOf(BotTokens("bot-planner", 30, 40, 5)),
            month = listOf(BotTokens("bot-planner", 50, 60, 7))
        ),
        cpu = CpuUsage(50.0, 12.5, List(28) { it.toDouble() }),
        memory = MemoryUsage(12000, 16000),
        gpu = GpuUsage("Test GPU", 95.0, 1024.0, 24564.0, 250.5, 450.0, 72.0),
        plug = PlugUsage(183.4),
        cpuTemperatureC = 61.5
    )

    @Test
    fun parsesCompleteResponseWithTwentyEightCoresAndUnknownFields() {
        assertEquals(expectedUsage, parseUsage(fullUsageJson))
    }

    @Test
    fun parsesNullCpuTemperature() {
        val body = fullUsageJson.replace("\"cpu_temperature_c\": 61.5", "\"cpu_temperature_c\": null")

        assertEquals(expectedUsage.copy(cpuTemperatureC = null), parseUsage(body))
    }

    @Test
    fun parsesResponseWithoutCpuTemperatureField() {
        val body = fullUsageJson.replace("\"cpu_temperature_c\": 61.5,", "")

        assertEquals(expectedUsage.copy(cpuTemperatureC = null), parseUsage(body))
    }

    @Test
    fun parsesPlugWithNullWatts() {
        val body = fullUsageJson.replace(
            "\"plug\": {\"watts\": 183.4}",
            "\"plug\": {\"watts\": null}"
        )

        assertEquals(expectedUsage.copy(plug = PlugUsage(null)), parseUsage(body))
    }

    @Test
    fun parsesNullPlug() {
        val body = fullUsageJson.replace("\"plug\": {\"watts\": 183.4}", "\"plug\": null")

        assertEquals(expectedUsage.copy(plug = null), parseUsage(body))
    }

    @Test
    fun parsesResponseWithoutPlugField() {
        val body = fullUsageJson.replace("\"plug\": {\"watts\": 183.4},", "")

        assertEquals(expectedUsage.copy(plug = null), parseUsage(body))
    }

    @Test
    fun parsesMissingCoresAndNullHardwareValues() {
        val body = """
            {
              "tokens": {"today": [], "week": []},
              "cpu": {"percent": null, "watts": null},
              "memory": null,
              "gpu": null
            }
        """.trimIndent()
        val expected = Usage(
            tokens = TokenTable(emptyList(), emptyList()),
            cpu = CpuUsage(null, null),
            memory = null,
            gpu = null
        )

        assertEquals(expected, parseUsage(body))
    }

    @Test
    fun parsesResponseWithoutMonthAsNull() {
        val body = fullUsageJson.replace(
            ",\n    \"month\": [\n      {\"bot\": \"bot-planner\", \"input\": 50, \"output\": 60, \"cached\": 7}\n    ]",
            ""
        )

        assertEquals(expectedUsage.copy(tokens = expectedUsage.tokens.copy(month = null)), parseUsage(body))
    }

    @Test
    fun parsesEmptyMonth() {
        val body = fullUsageJson.replace(
            "\"month\": [\n      {\"bot\": \"bot-planner\", \"input\": 50, \"output\": 60, \"cached\": 7}\n    ]",
            "\"month\": []"
        )

        assertEquals(emptyList<BotTokens>(), parseUsage(body)?.tokens?.month)
    }

    @Test
    fun rejectsInvalidJson() {
        assertEquals(null, parseUsage("not JSON"))
        assertEquals(null, parseUsage("{}"))
    }

    @Test
    fun parsesModelSpeed() {
        val body = fullUsageJson.replace(
            "\"cpu_temperature_c\": 61.5,",
            "\"cpu_temperature_c\": 61.5,\n          \"model_speed\": {\"state\": \"writing\", \"output_per_s\": 86.5, \"input_per_s\": 3000.2},"
        )

        assertEquals(
            expectedUsage.copy(modelSpeed = ModelSpeed("writing", 86.5, 3000.2)),
            parseUsage(body)
        )
    }

    @Test
    fun parsesNullModelSpeed() {
        val body = fullUsageJson.replace(
            "\"cpu_temperature_c\": 61.5,",
            "\"cpu_temperature_c\": 61.5,\n          \"model_speed\": null,"
        )

        assertEquals(expectedUsage, parseUsage(body))
    }

    @Test
    fun parsesResponseWithoutModelSpeedAsNull() {
        assertEquals(expectedUsage, parseUsage(fullUsageJson))
    }

    @Test
    fun parsesModelSpeedWithNullValues() {
        val body = fullUsageJson.replace(
            "\"cpu_temperature_c\": 61.5,",
            "\"cpu_temperature_c\": 61.5,\n          \"model_speed\": {\"state\": null, \"output_per_s\": null, \"input_per_s\": null},"
        )

        assertEquals(expectedUsage.copy(modelSpeed = ModelSpeed()), parseUsage(body))
    }

    @Test
    fun mapsKnownModelSpeedPhases() {
        assertEquals(SpeedPhase.IDLE, ModelSpeed("idle").phase())
        assertEquals(SpeedPhase.READING, ModelSpeed("reading").phase())
        assertEquals(SpeedPhase.WRITING, ModelSpeed("writing", 86.5).phase())
    }

    @Test
    fun mapsUnknownModelSpeedPhases() {
        assertEquals(SpeedPhase.UNKNOWN, ModelSpeed().phase())
        assertEquals(SpeedPhase.UNKNOWN, ModelSpeed("other").phase())
        assertEquals(SpeedPhase.UNKNOWN, ModelSpeed("writing").phase())
    }

    @Test
    fun formatNumberUsesRequestedLocale() {
        val polish = Locale.forLanguageTag("pl")

        assertEquals("12.5", formatNumber(12.5, Locale.ENGLISH))
        assertEquals("12,5", formatNumber(12.5, polish))
        assertEquals("0.0", formatNumber(0.0, Locale.ENGLISH))
        assertEquals("0,0", formatNumber(0.0, polish))
    }

    @Test
    fun formatGbUsesRequestedLocale() {
        val polish = Locale.forLanguageTag("pl")

        assertEquals("12.5", formatGb(12800.0, Locale.ENGLISH))
        assertEquals("12,5", formatGb(12800.0, polish))
    }

    @Test
    fun compactCountUsesOneLocalizedFractionDigit() {
        val polish = Locale.forLanguageTag("pl-PL")
        val cases = listOf(
            0L to ("0" to "0"),
            999L to ("999" to "999"),
            1000L to ("1k" to "1k"),
            712907L to ("712.9k" to "712,9k"),
            999950L to ("1M" to "1M"),
            2516001L to ("2.5M" to "2,5M")
        )

        for ((value, expected) in cases) {
            assertEquals(expected.first, compactCount(value, Locale.US))
            assertEquals(expected.second, compactCount(value, polish))
        }
    }

    @Test
    fun totalOutputSkipsBotsWithoutOutputData() {
        val bots = listOf(
            BotTokens("bot-planner", 1, 100, 2),
            BotTokens("bot-coder", null, null, null),
            BotTokens("bot-reviewer", 3, 250, 4)
        )

        assertEquals(350L, bots.totalOutput())
    }
}
