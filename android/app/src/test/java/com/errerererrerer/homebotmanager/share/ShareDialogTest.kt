package com.errerererrerer.homebotmanager.share

import org.junit.Assert.assertEquals
import org.junit.Test

class ShareDialogTest {
    @Test
    fun contentSchemeIsShareable() {
        assertEquals(true, isShareable("content"))
    }

    @Test
    fun fileSchemeIsNotShareable() {
        assertEquals(false, isShareable("file"))
    }

    @Test
    fun httpSchemeIsNotShareable() {
        assertEquals(false, isShareable("http"))
    }

    @Test
    fun missingSchemeIsNotShareable() {
        assertEquals(false, isShareable(null))
    }

    @Test
    fun joinDraftUsesSharedTextWhenDraftIsEmpty() {
        assertEquals("shared text", joinDraft("", "shared text"))
    }

    @Test
    fun joinDraftAppendsSharedTextOnNewLine() {
        assertEquals("existing\nshared text", joinDraft("existing", "shared text"))
    }

    @Test
    fun joinDraftKeepsDraftWhenSharedTextIsEmpty() {
        assertEquals("existing", joinDraft("existing", ""))
        assertEquals("", joinDraft("", ""))
    }
}
