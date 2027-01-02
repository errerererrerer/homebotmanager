package com.errerererrerer.roost.usage

import org.junit.Assert.assertEquals
import org.junit.Test

class HourlySpeedChartTest {
    @Test
    fun scaleHasRoundValuesThatReachTheMaximum() {
        assertEquals(listOf(0, 100, 200, 300), speedScale(221.4))
        assertEquals(listOf(0, 50, 100, 150), speedScale(105.0))
        assertEquals(listOf(0, 10, 20, 30, 40), speedScale(40.0))
        assertEquals(listOf(0, 1), speedScale(0.4))
        assertEquals(listOf(0, 1), speedScale(0.0))
    }

    @Test
    fun hourLabelsStandEverySixHoursAndAtTheLastOne() {
        assertEquals(listOf(0, 6, 12, 18, 23), hourLabelIndexes(24))
        assertEquals(listOf(0, 7), hourLabelIndexes(8))
        assertEquals(listOf(0), hourLabelIndexes(1))
        assertEquals(emptyList<Int>(), hourLabelIndexes(0))
    }

    @Test
    fun hourLabelsThatWouldTouchAreLeftOut() {
        val edges = listOf(0f to 40f, 60f to 100f, 103f to 143f)
        assertEquals(setOf(0, 2), labelsThatFit(edges, gap = 8f))
        assertEquals(setOf(0, 1, 2), labelsThatFit(edges, gap = 3f))
        assertEquals(setOf(1), labelsThatFit(listOf(0f to 40f, 10f to 50f), gap = 8f))
        assertEquals(emptySet<Int>(), labelsThatFit(emptyList(), gap = 8f))
    }

    @Test
    fun fingerChoosesTheNearestHourWithAValue() {
        val columns = ChartColumns(left = 30f, right = 260f, count = 24)
        val points = listOf(HourlySpeedPoint(0, 10.0), HourlySpeedPoint(5, 20.0), HourlySpeedPoint(23, 30.0))

        assertEquals(30f, columns.x(0), 0.01f)
        assertEquals(260f, columns.x(23), 0.01f)
        assertEquals(points[0], columns.nearest(-5f, points))
        assertEquals(points[1], columns.nearest(100f, points))
        assertEquals(points[2], columns.nearest(900f, points))
        assertEquals(null, columns.nearest(100f, emptyList()))
        assertEquals(30f, ChartColumns(30f, 260f, 1).x(0), 0.01f)
    }

    @Test
    fun valueBoxStandsNextToThePointInsideTheChart() {
        assertEquals(58, valueBoxLeft(pointX = 50f, boxWidth = 100, width = 300, gap = 8f))
        assertEquals(92, valueBoxLeft(pointX = 200f, boxWidth = 100, width = 300, gap = 8f))
        assertEquals(0, valueBoxLeft(pointX = 60f, boxWidth = 200, width = 100, gap = 8f))
        assertEquals(50, valueBoxLeft(pointX = 140f, boxWidth = 250, width = 300, gap = 8f))
    }
}
