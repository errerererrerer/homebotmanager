package com.errerererrerer.roost.language

import java.io.IOException
import java.util.Locale
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class LanguageTest {
    @Test
    fun languageOptionsHaveUniqueNonEmptyCodes() {
        val codes = LANGUAGE_OPTIONS.map { it.code }

        assertEquals(codes.size, codes.toSet().size)
        assertTrue(codes.all { it.isNotEmpty() })
    }

    @Test
    fun languageCodesMapToLocales() {
        assertEquals(Locale.ENGLISH, LANGUAGE_OPTIONS[0].locale)
        assertEquals(Locale.forLanguageTag("pl"), LANGUAGE_OPTIONS[1].locale)
    }

    @Test
    fun languageForCodeReturnsKnownOptionOrEnglishFallback() {
        assertEquals(LanguageOption("pl"), languageForCode("pl"))
        assertEquals(LanguageOption("en"), languageForCode(null))
        assertEquals(LanguageOption("en"), languageForCode("de"))
    }

    @Test
    fun missingSavedCodeDefaultsToEnglish() {
        val manager = LanguageManager(FakeLanguageStore())

        assertEquals(LanguageOption("en"), manager.current.value)
    }

    @Test
    fun savedPolishCodeIsLoaded() {
        val manager = LanguageManager(FakeLanguageStore(savedCode = "pl"))

        assertEquals(LanguageOption("pl"), manager.current.value)
    }

    @Test
    fun unknownSavedCodeFallsBackToEnglish() {
        val manager = LanguageManager(FakeLanguageStore(savedCode = "de"))

        assertEquals(LanguageOption("en"), manager.current.value)
    }

    @Test
    fun selectedLanguageIsSavedAndReloadedByNewManager() = runTest {
        val store = FakeLanguageStore()
        val manager = LanguageManager(store)

        manager.select(LanguageOption("pl"))

        assertEquals("pl", store.savedCode)
        assertEquals(LanguageOption("pl"), manager.current.value)
        assertEquals(LanguageOption("pl"), LanguageManager(store).current.value)
    }

    @Test
    fun failedSaveDoesNotUpdateCurrent() {
        val store = FakeLanguageStore(failSave = true)
        val manager = LanguageManager(store)

        val error = assertThrows(IOException::class.java) {
            runTest { manager.select(LanguageOption("pl")) }
        }

        assertEquals("Save failed", error.message)
        assertEquals(null, store.savedCode)
        assertEquals(LanguageOption("en"), manager.current.value)
    }
}

private class FakeLanguageStore(
    var savedCode: String? = null,
    private val failSave: Boolean = false
) : LanguageStore {
    override fun load(): String? = savedCode

    override suspend fun save(code: String) {
        if (failSave) {
            throw IOException("Save failed")
        }
        savedCode = code
    }
}
