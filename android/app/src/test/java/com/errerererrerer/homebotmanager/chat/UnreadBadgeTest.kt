package com.errerererrerer.homebotmanager.chat

import org.junit.Assert.assertEquals
import org.junit.Test

class UnreadBadgeTest {
    @Test
    fun formatsUnreadCounts() {
        assertEquals(null, unreadText(-1))
        assertEquals(null, unreadText(0))
        assertEquals("1", unreadText(1))
        assertEquals("99", unreadText(99))
        assertEquals("99+", unreadText(100))
        assertEquals("99+", unreadText(500))
    }
}
