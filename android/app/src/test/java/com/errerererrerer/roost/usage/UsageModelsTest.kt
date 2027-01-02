package com.errerererrerer.roost.usage

import com.errerererrerer.roost.formatDateText
import java.time.ZoneId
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
    fun gpuPowersNumberOnlySeveralCardsAndSkipUnknownPower() {
        val first = GpuUsage("First GPU", 10.0, null, null, 100.0, 200.0, null)
        val second = GpuUsage(null, null, null, null, 50.0, null, null)

        assertEquals(listOf(GpuPower(null, "First GPU", 100.0, 200.0)), gpuPowers(listOf(first)))
        assertEquals(
            listOf(GpuPower(1, "First GPU", 100.0, 200.0), GpuPower(3, null, 50.0, null)),
            gpuPowers(listOf(first, first.copy(watts = null), second))
        )
        assertEquals(emptyList<GpuPower>(), gpuPowers(null))
    }

    @Test
    fun parsesCompleteResponseWithTwentyEightCoresAndUnknownFields() {
        assertEquals(expectedUsage, parseUsage(fullUsageJson))
    }

    @Test
    fun parsesExperimentalGpuFlag() {
        val body = fullUsageJson.replace(
            "\"temperature_c\": 72.0",
            "\"temperature_c\": 72.0,\n            \"experimental\": true"
        )
        val gpu = requireNotNull(requireNotNull(parseUsage(body)).gpu)

        assertEquals(true, gpu.experimental)
    }

    @Test
    fun defaultsMissingExperimentalGpuFlagToFalse() {
        val gpu = requireNotNull(requireNotNull(parseUsage(fullUsageJson)).gpu)

        assertEquals(false, gpu.experimental)
    }

    @Test
    fun parsesExplicitFalseExperimentalGpuFlag() {
        val body = fullUsageJson.replace(
            "\"temperature_c\": 72.0",
            "\"temperature_c\": 72.0,\n            \"experimental\": false"
        )
        val gpu = requireNotNull(requireNotNull(parseUsage(body)).gpu)

        assertEquals(false, gpu.experimental)
    }

    @Test
    fun experimentalGpuFlagDoesNotCountAsMeasurement() {
        val empty = GpuUsage(
            "Test GPU", null, null, null, null, null, null, experimental = true
        )

        assertEquals(false, empty.hasData())
        assertEquals(true, empty.copy(percent = 1.0).hasData())
        assertEquals(true, empty.copy(memoryUsedMb = 1.0).hasData())
        assertEquals(true, empty.copy(memoryTotalMb = 1.0).hasData())
        assertEquals(false, empty.copy(watts = 1.0, limitWatts = 2.0).hasData())
        assertEquals(true, empty.copy(temperatureC = 1.0).hasData())
        assertEquals(true, empty.copy(experimental = false, percent = 1.0).hasData())
    }

    @Test
    fun parsesUptimeSeconds() {
        val body = fullUsageJson.replace(
            "\"cpu_temperature_c\": 61.5",
            "\"cpu_temperature_c\": 61.5,\n          \"uptime_seconds\": 123"
        )

        assertEquals(expectedUsage.copy(uptimeSeconds = 123L), parseUsage(body))
    }

    @Test
    fun parsesMissingUptimeSecondsAsNull() {
        val usage = requireNotNull(parseUsage(fullUsageJson))

        assertEquals(null, usage.uptimeSeconds)
    }

    @Test
    fun parsesNullUptimeSeconds() {
        val body = fullUsageJson.replace(
            "\"cpu_temperature_c\": 61.5",
            "\"cpu_temperature_c\": 61.5,\n          \"uptime_seconds\": null"
        )
        val usage = requireNotNull(parseUsage(body))

        assertEquals(null, usage.uptimeSeconds)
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
    fun parsesAllTimeTokensAndModelProgram() {
        val body = """
            {
              "tokens": {
                "today": [],
                "week": [],
                "all_time": [
                  {"bot": "bot-planner", "input": 100, "output": 200, "cached": 7}
                ],
                "all_time_since": 1704067200
              },
              "cpu": null,
              "memory": null,
              "gpu": null,
              "model_speed": {"state": "loaded", "program": "Ollama"}
            }
        """.trimIndent()
        val expected = Usage(
            tokens = TokenTable(
                today = emptyList(),
                week = emptyList(),
                allTime = listOf(BotTokens("bot-planner", 100, 200, 7)),
                allTimeSince = 1704067200L
            ),
            cpu = null,
            memory = null,
            gpu = null,
            modelSpeed = ModelSpeed(state = "loaded", program = "Ollama")
        )

        assertEquals(expected, parseUsage(body))
    }

    @Test
    fun parsesOlderResponseWithNullAllTimeFieldsAndProgram() {
        val body = fullUsageJson.replace(
            "\"cpu_temperature_c\": 61.5,",
            "\"cpu_temperature_c\": 61.5,\n          \"model_speed\": {\"state\": \"writing\", \"output_per_s\": 86.5, \"input_per_s\": 3000.2},"
        )
        val expected = expectedUsage.copy(
            modelSpeed = ModelSpeed("writing", 86.5, 3000.2)
        )

        assertEquals(expected, parseUsage(body))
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
        assertEquals(SpeedPhase.IDLE, ModelSpeed("idle", program = "Ollama").phase())
        assertEquals(SpeedPhase.READING, ModelSpeed("reading").phase())
        assertEquals(SpeedPhase.WRITING, ModelSpeed("writing", 86.5).phase())
        assertEquals(SpeedPhase.NOT_REPORTED, ModelSpeed("loaded", program = "Ollama").phase())
    }

    @Test
    fun mapsUnknownModelSpeedPhases() {
        assertEquals(SpeedPhase.UNKNOWN, ModelSpeed(program = "Ollama").phase())
        assertEquals(SpeedPhase.UNKNOWN, ModelSpeed("other").phase())
        assertEquals(SpeedPhase.UNKNOWN, ModelSpeed("writing").phase())
    }

    @Test
    fun returnsReportedPeriodsAndRows() {
        val today = listOf(BotTokens("today", 1, 2, 3))
        val week = listOf(BotTokens("week", 4, 5, 6))
        val month = listOf(BotTokens("month", 7, 8, 9))
        val allTime = listOf(BotTokens("all", 10, 11, 12))
        val tokens = TokenTable(today, week, month, allTime, 1704067200L)

        assertEquals(
            listOf(UsagePeriod.TODAY, UsagePeriod.WEEK, UsagePeriod.MONTH, UsagePeriod.ALL_TIME),
            tokens.periods()
        )
        assertEquals(today, tokens.rows(UsagePeriod.TODAY))
        assertEquals(week, tokens.rows(UsagePeriod.WEEK))
        assertEquals(month, tokens.rows(UsagePeriod.MONTH))
        assertEquals(allTime, tokens.rows(UsagePeriod.ALL_TIME))
    }

    @Test
    fun omitsMissingOptionalPeriodsAndReturnsNoRows() {
        val today = listOf(BotTokens("today", 1, 2, 3))
        val week = listOf(BotTokens("week", 4, 5, 6))
        val month = listOf(BotTokens("month", 7, 8, 9))
        val threePeriods = TokenTable(today, week, month)
        val twoPeriods = TokenTable(today, week)

        assertEquals(
            listOf(UsagePeriod.TODAY, UsagePeriod.WEEK, UsagePeriod.MONTH),
            threePeriods.periods()
        )
        assertEquals(listOf(UsagePeriod.TODAY, UsagePeriod.WEEK), twoPeriods.periods())
        assertEquals(emptyList<BotTokens>(), threePeriods.rows(UsagePeriod.ALL_TIME))
        assertEquals(emptyList<BotTokens>(), twoPeriods.rows(UsagePeriod.MONTH))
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
    fun formatDateUsesLocaleAndZone() {
        val epochSeconds = 1704065400L
        val polish = Locale.forLanguageTag("pl-PL")
        val utc = ZoneId.of("UTC")
        val warsaw = ZoneId.of("Europe/Warsaw")

        assertEquals("Dec 31, 2023", formatDate(epochSeconds, Locale.US, utc))
        assertEquals("Jan 1, 2024", formatDate(epochSeconds, Locale.US, warsaw))
        assertEquals(
            "\u0033\u0031 \u0067\u0072\u0075 \u0032\u0030\u0032\u0033",
            formatDate(epochSeconds, polish, utc)
        )
        assertEquals(
            "\u0031 \u0073\u0074\u0079 \u0032\u0030\u0032\u0034",
            formatDate(epochSeconds, polish, warsaw)
        )
    }

    @Test
    fun formatDateDelegatesToSharedFormatterInNonUtcZone() {
        val epochSeconds = 1704065400L
        val warsaw = ZoneId.of("Europe/Warsaw")

        assertEquals(formatDateText(epochSeconds, Locale.US, warsaw), formatDate(epochSeconds, Locale.US, warsaw))
        assertEquals("Jan 1, 2024", formatDate(epochSeconds, Locale.US, warsaw))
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
            2516001L to ("2.5M" to "2,5M"),
            999949999L to ("999.9M" to "999,9M"),
            999950000L to ("1G" to "1G"),
            1507135403L to ("1.5G" to "1,5G")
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

    @Test
    fun parsesCpuNameCoreCountAndMultipleGpus() {
        val body = """
            {
              "tokens": {"today": [], "week": []},
              "cpu": {
                "percent": 50.0,
                "watts": 12.5,
                "cores": [0.0, 1.0],
                "name": "Test CPU",
                "core_count": 2
              },
              "memory": null,
              "gpu": null,
              "gpus": [
                {
                  "name": "First GPU",
                  "percent": 10.0,
                  "memory_used_mb": 1024.0,
                  "memory_total_mb": 2048.0,
                  "watts": 100.0,
                  "limit_watts": 200.0,
                  "temperature_c": 60.0
                },
                {
                  "name": null,
                  "percent": null,
                  "memory_used_mb": null,
                  "memory_total_mb": null,
                  "watts": null,
                  "limit_watts": null,
                  "temperature_c": null
                }
              ]
            }
        """.trimIndent()
        val first = GpuUsage("First GPU", 10.0, 1024.0, 2048.0, 100.0, 200.0, 60.0)
        val second = GpuUsage(null, null, null, null, null, null, null)
        val expected = Usage(
            tokens = TokenTable(emptyList(), emptyList()),
            cpu = CpuUsage(50.0, 12.5, listOf(0.0, 1.0), "Test CPU", 2),
            memory = null,
            gpu = null,
            gpus = listOf(first, second)
        )

        assertEquals(expected, parseUsage(body))
        assertEquals(listOf(first, second), parseUsage(body)?.gpuCards())
    }

    @Test
    fun parsesOlderHardwareResponseWithNullNewFields() {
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
    fun gpuCardsReturnsReportedCardsAndLegacyFallback() {
        val first = GpuUsage("First GPU", 10.0, null, null, null, null, null)
        val second = GpuUsage("Second GPU", 20.0, null, null, null, null, null)
        val legacy = expectedUsage.gpu

        assertEquals(
            listOf(first, second),
            expectedUsage.copy(gpu = first, gpus = listOf(first, second)).gpuCards()
        )
        assertEquals(listOf(legacy), expectedUsage.copy(gpus = null).gpuCards())
        assertEquals(null, expectedUsage.copy(gpu = null, gpus = null).gpuCards())
        assertEquals(emptyList<GpuUsage>(), expectedUsage.copy(gpus = emptyList()).gpuCards())
    }

    @Test
    fun gpuCardsParsesEmptyListAndOlderResponses() {
        val legacy = expectedUsage.gpu
        assertEquals(listOf(legacy), parseUsage(fullUsageJson)?.gpuCards())

        val withoutGpu = fullUsageJson.substringBefore("\"gpu\": {") +
            "\"gpu\": null,\n          \"plug\":" +
            fullUsageJson.substringAfter("\"plug\":")
        val parsed = parseUsage(withoutGpu)
        assertEquals(expectedUsage.copy(gpu = null), parsed)
        assertEquals(null, parsed?.gpuCards())

        val empty = fullUsageJson.replace(
            "\"cpu_temperature_c\": 61.5,",
            "\"cpu_temperature_c\": 61.5,\n          \"gpus\": [],"
        )
        assertEquals(emptyList<GpuUsage>(), parseUsage(empty)?.gpuCards())
    }

    @Test
    fun hasDataRequiresOneMeasurement() {
        val empty = GpuUsage("Test GPU", null, null, null, null, null, null)

        assertEquals(false, empty.hasData())
        assertEquals(true, empty.copy(percent = 1.0).hasData())
        assertEquals(true, empty.copy(memoryUsedMb = 1.0).hasData())
        assertEquals(true, empty.copy(memoryTotalMb = 1.0).hasData())
        assertEquals(false, empty.copy(watts = 1.0, limitWatts = 1.0).hasData())
        assertEquals(true, empty.copy(temperatureC = 1.0).hasData())
    }
}
