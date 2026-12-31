package com.errerererrerer.roost.usage

import org.junit.Assert.assertEquals
import org.junit.Test

class UsageHardwareTest {
    @Test
    fun coreRowsHandlesEmptyAndSingleCore() {
        assertEquals(emptyList<List<Int>>(), coreRows(0, 2))
        assertEquals(emptyList<List<Int>>(), coreRows(0, 4))
        assertEquals(listOf(listOf(0)), coreRows(1, 2))
        assertEquals(listOf(listOf(0)), coreRows(1, 4))
    }

    @Test
    fun coreRowsUsesConsecutiveRows() {
        assertEquals(
            listOf(listOf(0, 1), listOf(2, 3)),
            coreRows(4, 2)
        )
        assertEquals(
            listOf(listOf(0, 1, 2, 3)),
            coreRows(4, 4)
        )
        assertEquals(
            listOf(listOf(0, 1), listOf(2, 3), listOf(4)),
            coreRows(5, 2)
        )
        assertEquals(
            listOf(listOf(0, 1, 2, 3), listOf(4)),
            coreRows(5, 4)
        )
    }

    @Test
    fun coreRowsSplitsTwentyEightCoresWithoutReordering() {
        val twoColumns = coreRows(28, 2)
        val fourColumns = coreRows(28, 4)

        assertEquals(
            List(14) { index -> listOf(index * 2, index * 2 + 1) },
            twoColumns
        )
        assertEquals(
            List(7) { index -> (index * 4 until index * 4 + 4).toList() },
            fourColumns
        )
        assertEquals((0 until 28).toList(), twoColumns.flatten())
        assertEquals((0 until 28).toList(), fourColumns.flatten())
    }
}
