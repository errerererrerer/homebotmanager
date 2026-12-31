package com.errerererrerer.roost

import java.time.ZoneId
import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Test

class TimeFormattingTest {
    private val utc = ZoneId.of("UTC")
    private val warsaw = ZoneId.of("Europe/Warsaw")

    @Test
    fun localizedDateAndTimeUseEpochAndRequestedZone() {
        val epochSeconds = 1704065400L

        assertEquals("Dec 31, 2023", formatDateText(epochSeconds, Locale.US, utc))
        assertEquals("23:30", formatTimeText(epochSeconds, Locale.UK, utc))
        assertEquals("Jan 1, 2024", formatDateText(epochSeconds, Locale.US, warsaw))
        assertEquals("00:30", formatTimeText(epochSeconds, Locale.UK, warsaw))
    }

    @Test
    fun durationPartsClampFloorAndChooseDayMode() {
        assertEquals(DurationParts(0, 0, 0), durationParts(-59))
        assertEquals(DurationParts(0, 0, 0), durationParts(59))
        assertEquals(DurationParts(0, 0, 0), durationParts(0, includeDays = true))
        assertEquals(DurationParts(0, 1, 0), durationParts(3600))
        assertEquals(DurationParts(0, 1, 0), durationParts(3600, includeDays = true))
        assertEquals(DurationParts(0, 25, 0), durationParts(90000))
        assertEquals(DurationParts(1, 0, 0), durationParts(86400, includeDays = true))
        assertEquals(DurationParts(1, 1, 0), durationParts(90000, includeDays = true))
        assertEquals(DurationParts(1, 1, 1), durationParts(90060, includeDays = true))
    }
}
