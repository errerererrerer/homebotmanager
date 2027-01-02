package com.errerererrerer.roost.usage

import com.errerererrerer.roost.R
import java.time.ZoneId
import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Test

class UsageStatsTest {
    private val oldUsageJson = """
        {
          "tokens": {
            "today": [{"bot": "bot-coder", "input": 1000, "output": 2500, "cached": 250}],
            "week": []
          },
          "cpu": {"percent": 12.5, "watts": null},
          "memory": {"used_mb": 12800, "total_mb": 16384},
          "gpu": null
        }
    """.trimIndent()

    private val oldUsage = Usage(
        tokens = TokenTable(
            today = listOf(BotTokens("bot-coder", 1000, 2500, 250)),
            week = emptyList()
        ),
        cpu = CpuUsage(percent = 12.5, watts = null),
        memory = MemoryUsage(usedMb = 12800, totalMb = 16384),
        gpu = null
    )

    @Test
    fun parsesMaximaAndGivesThemToTheCards() {
        val body = oldUsageJson.replace(
            "\"gpu\": null",
            """
            "gpu": null,
            "maxima": {
              "since": 100,
              "cpu_percent": {"value": 91.5, "time": 200},
              "cpu_watts": null,
              "plug_watts": {"value": 420.0, "time": 300},
              "gpus": [{"percent": null, "watts": {"value": 350.0, "time": 400}, "temperature_c": null}]
            }
            """.trimIndent()
        )
        val watts = Maximum(350.0, 400)
        val maxima = UsageMaxima(
            since = 100,
            cpuPercent = Maximum(91.5, 200),
            plugWatts = Maximum(420.0, 300),
            gpus = listOf(GpuMaxima(watts = watts))
        )
        val card = GpuUsage("GPU", null, null, null, 20.0, null, null)

        assertEquals(oldUsage.copy(maxima = maxima), parseUsage(body))
        assertEquals(
            listOf(GpuPower(1, "GPU", 20.0, null, watts), GpuPower(2, "GPU", 20.0, null)),
            gpuPowers(listOf(card, card), maxima)
        )
    }

    @Test
    fun parsesOldResponseWithoutResponseStats() {
        val parsed = requireNotNull(parseUsage(oldUsageJson))
        val cpu = requireNotNull(parsed.cpu)
        val memory = requireNotNull(parsed.memory)

        assertEquals(oldUsage, parsed)
        assertEquals(null, parsed.responseStats)
        assertEquals("2.5k", compactCount(parsed.tokens.today.totalOutput(), Locale.US))
        assertEquals("12.5", formatNumber(requireNotNull(cpu.percent), Locale.US))
        assertEquals("12.5", formatGb(memory.usedMb.toDouble(), Locale.US))
    }

    private val fullPeriodJson = """
        {
          "output_tokens": 400,
          "response_count": 1,
          "tokens_per_response": 100.0,
          "tokens_per_conversation": 100.0,
          "tok_s": 133.33333333333334,
          "ttft_s": 0.375,
          "response_s": 10.25,
          "since": 1700002779.75,
          "complete": false,
          "bots": [
            {"bot": "bot-coder", "output_tokens": 100, "response_count": 1, "tokens_per_response": 100.0}
          ],
          "unknown_field": "ignored"
        }
    """.trimIndent()

    private val fullStatsJson = """
        {
          "today": $fullPeriodJson,
          "week": $fullPeriodJson,
          "month": $fullPeriodJson,
          "all_time": $fullPeriodJson,
          "last_hour": 133.33333333333334,
          "last_24h": 133.33333333333334,
          "last_7d": 133.33333333333334,
          "max_7d": 150.0,
          "hourly": [
            {"hour_start": 1699999200, "tok_s": 133.33333333333334},
            {"hour_start": 1700002800, "tok_s": null}
          ]
        }
    """.trimIndent()

    private val fullUsageJson = oldUsageJson.replace(
        "\"gpu\": null",
        "\"gpu\": null,\n          \"response_stats\": $fullStatsJson"
    )

    private val expectedBot = ResponseBot(
        bot = "bot-coder",
        outputTokens = 100,
        responseCount = 1,
        tokensPerResponse = 100.0
    )

    private val expectedPeriod = ResponsePeriod(
        outputTokens = 400,
        responseCount = 1,
        tokensPerResponse = 100.0,
        tokensPerConversation = 100.0,
        tokS = 133.33333333333334,
        ttftS = 0.375,
        responseS = 10.25,
        since = 1700002779.75,
        complete = false,
        bots = listOf(expectedBot)
    )

    private val expectedStats = ResponseStats(
        today = expectedPeriod,
        week = expectedPeriod,
        month = expectedPeriod,
        allTime = expectedPeriod,
        lastHour = 133.33333333333334,
        last24h = 133.33333333333334,
        last7d = 133.33333333333334,
        max7d = 150.0,
        hourly = listOf(
            HourlyResponse(hourStart = 1699999200, tokS = 133.33333333333334),
            HourlyResponse(hourStart = 1700002800, tokS = null)
        )
    )

    @Test
    fun parsesCompleteResponseStats() {
        val expected = oldUsage.copy(responseStats = expectedStats)

        assertEquals(expected, parseUsage(fullUsageJson))
    }

    @Test
    fun parsesMissingAndNullStatsValues() {
        val body = oldUsageJson.replace(
            "\"gpu\": null",
            """
            "gpu": null,
            "response_stats": {
              "today": {"output_tokens": null, "bots": [{}]},
              "week": null,
              "last_hour": null,
              "hourly": [{"hour_start": null, "tok_s": null}, {}]
            }
            """.trimIndent()
        )
        val expected = ResponseStats(
            today = ResponsePeriod(bots = listOf(ResponseBot())),
            hourly = listOf(HourlyResponse(), HourlyResponse())
        )

        assertEquals(oldUsage.copy(responseStats = expected), parseUsage(body))
    }

    @Test
    fun parsesNullResponseStats() {
        val body = oldUsageJson.replace(
            "\"gpu\": null",
            "\"gpu\": null, \"response_stats\": null"
        )

        assertEquals(oldUsage, parseUsage(body))
    }

    @Test
    fun mapsPeriodsAndPreservesHourlyGaps() {
        val stats = requireNotNull(parseUsage(fullUsageJson)?.responseStats)
        val mapped = ResponseStats(
            today = ResponsePeriod(outputTokens = 1),
            week = ResponsePeriod(outputTokens = 2),
            month = ResponsePeriod(outputTokens = 3),
            allTime = ResponsePeriod(outputTokens = 4)
        )

        assertEquals(null, stats.hourly[1].tokS)
        assertEquals(mapped.today, mapped.period(UsagePeriod.TODAY))
        assertEquals(mapped.week, mapped.period(UsagePeriod.WEEK))
        assertEquals(mapped.month, mapped.period(UsagePeriod.MONTH))
        assertEquals(mapped.allTime, mapped.period(UsagePeriod.ALL_TIME))
    }

    @Test
    fun hourlySpeedPointsKeepNullGapsAndIgnoreEmptyData() {
        val hourly = listOf(
            HourlyResponse(hourStart = 100, tokS = 10.0),
            HourlyResponse(hourStart = 200, tokS = null),
            HourlyResponse(hourStart = 300, tokS = 20.0),
            HourlyResponse(hourStart = 400, tokS = 30.0)
        )

        assertEquals(
            listOf(
                HourlySpeedPoint(index = 0, value = 10.0),
                HourlySpeedPoint(index = 2, value = 20.0),
                HourlySpeedPoint(index = 3, value = 30.0)
            ),
            hourlySpeedPoints(hourly)
        )
        assertEquals(
            emptyList<HourlySpeedPoint>(),
            hourlySpeedPoints(listOf(HourlyResponse(tokS = null), HourlyResponse(tokS = null)))
        )
    }

    @Test
    fun responseSinceTextUsesPhoneZoneAndOmitsMissingDate() {
        val phoneZone = ZoneId.of("Europe/Warsaw")

        assertEquals(null, responseSinceText(null, Locale.US, phoneZone))
        assertEquals("Jan 1, 2024", responseSinceText(1704065400.75, Locale.US, phoneZone))
    }

    @Test
    fun responseMetricsSelectEveryPeriodAndOmitMissingValues() {
        val stats = ResponseStats(
            today = ResponsePeriod(tokensPerResponse = 1.0),
            week = ResponsePeriod(tokensPerConversation = 2.0),
            month = ResponsePeriod(tokS = 3.0),
            allTime = ResponsePeriod(ttftS = 4.0, responseS = 5.0)
        )

        assertEquals(
            listOf(UsageMetric(R.string.usage_tokens_per_response, 1.0)),
            responseMetrics(stats, UsagePeriod.TODAY)
        )
        assertEquals(
            listOf(UsageMetric(R.string.usage_tokens_per_conversation, 2.0)),
            responseMetrics(stats, UsagePeriod.WEEK)
        )
        assertEquals(
            listOf(UsageMetric(R.string.usage_tok_s, 3.0)),
            responseMetrics(stats, UsagePeriod.MONTH)
        )
        assertEquals(
            listOf(
                UsageMetric(R.string.usage_ttft_s, 4.0),
                UsageMetric(R.string.usage_response_s, 5.0)
            ),
            responseMetrics(stats, UsagePeriod.ALL_TIME)
        )
        assertEquals(emptyList<UsageMetric>(), responseMetrics(ResponseStats(), UsagePeriod.TODAY))
        assertEquals(emptyList<UsageMetric>(), responseMetrics(ResponseStats(), UsagePeriod.WEEK))
        assertEquals(emptyList<UsageMetric>(), responseMetrics(ResponseStats(), UsagePeriod.MONTH))
        assertEquals(emptyList<UsageMetric>(), responseMetrics(ResponseStats(), UsagePeriod.ALL_TIME))
        assertEquals(emptyList<UsageMetric>(), responseMetrics(null, UsagePeriod.TODAY))
        assertEquals(emptyList<UsageMetric>(), responseMetrics(null, UsagePeriod.WEEK))
        assertEquals(emptyList<UsageMetric>(), responseMetrics(null, UsagePeriod.MONTH))
        assertEquals(emptyList<UsageMetric>(), responseMetrics(null, UsagePeriod.ALL_TIME))
        val expectedMetrics = listOf(
            UsageMetric(R.string.usage_tokens_per_response, 100.0),
            UsageMetric(R.string.usage_tokens_per_conversation, 100.0),
            UsageMetric(R.string.usage_tok_s, 133.33333333333334),
            UsageMetric(R.string.usage_ttft_s, 0.375),
            UsageMetric(R.string.usage_response_s, 10.25)
        )
        assertEquals(
            expectedMetrics,
            responseMetrics(ResponseStats(today = expectedPeriod), UsagePeriod.TODAY)
        )
        assertEquals(
            expectedMetrics,
            responseMetrics(ResponseStats(week = expectedPeriod), UsagePeriod.WEEK)
        )
        assertEquals(
            expectedMetrics,
            responseMetrics(ResponseStats(month = expectedPeriod), UsagePeriod.MONTH)
        )
        assertEquals(
            expectedMetrics,
            responseMetrics(ResponseStats(allTime = expectedPeriod), UsagePeriod.ALL_TIME)
        )
    }

    @Test
    fun speedMetricsKeepOnlyReportedWindows() {
        val stats = ResponseStats(lastHour = 1.0, last24h = 2.0, last7d = 3.0, max7d = 4.0)

        assertEquals(
            listOf(
                UsageMetric(R.string.usage_last_hour, 1.0),
                UsageMetric(R.string.usage_last_24h, 2.0),
                UsageMetric(R.string.usage_last_7d, 3.0),
                UsageMetric(R.string.usage_max_7d, 4.0)
            ),
            speedMetrics(stats)
        )
        assertEquals(emptyList<UsageMetric>(), speedMetrics(ResponseStats()))
    }
}
