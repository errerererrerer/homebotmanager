package com.errerererrerer.roost.theme

import android.content.res.Configuration
import java.io.IOException
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class AppearanceTest {
    @Test
    fun appearanceForCodeReturnsKnownOptionOrSystemFallback() {
        assertEquals(AppearanceOption.LIGHT, appearanceForCode("light"))
        assertEquals(AppearanceOption.DARK, appearanceForCode("dark"))
        assertEquals(AppearanceOption.SYSTEM, appearanceForCode("system"))
        assertEquals(AppearanceOption.SYSTEM, appearanceForCode(null))
        assertEquals(AppearanceOption.SYSTEM, appearanceForCode(""))
        assertEquals(AppearanceOption.SYSTEM, appearanceForCode("unknown"))
    }

    @Test
    fun missingSavedCodeDefaultsToSystem() {
        val manager = AppearanceManager(FakeAppearanceStore())

        assertEquals(AppearanceOption.SYSTEM, manager.current.value)
    }

    @Test
    fun selectedAppearanceIsSavedAndReloadedByNewManager() = runTest {
        AppearanceOption.entries.forEach { option ->
            val store = FakeAppearanceStore()
            val manager = AppearanceManager(store)

            manager.select(option)

            assertEquals(option.code, store.savedCode)
            assertEquals(option, manager.current.value)
            assertEquals(option, AppearanceManager(store).current.value)
        }
    }

    @Test
    fun failedSaveDoesNotUpdateCurrent() {
        val store = FakeAppearanceStore(savedCode = "light", failSave = true)
        val manager = AppearanceManager(store)

        val error = assertThrows(IOException::class.java) {
            runTest { manager.select(AppearanceOption.DARK) }
        }

        assertEquals("Save failed", error.message)
        assertEquals("light", store.savedCode)
        assertEquals(AppearanceOption.LIGHT, manager.current.value)
    }

    @Test
    fun nightModeBitMapsEachAppearance() {
        assertEquals(Configuration.UI_MODE_NIGHT_NO, nightModeBit(AppearanceOption.LIGHT))
        assertEquals(Configuration.UI_MODE_NIGHT_YES, nightModeBit(AppearanceOption.DARK))
        assertEquals(null, nightModeBit(AppearanceOption.SYSTEM))
    }
}

private class FakeAppearanceStore(
    var savedCode: String? = null,
    private val failSave: Boolean = false
) : AppearanceStore {
    override fun load(): String? = savedCode

    override suspend fun save(code: String) {
        if (failSave) {
            throw IOException("Save failed")
        }
        savedCode = code
    }
}
