package com.errerererrerer.roost.language

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.w3c.dom.Element

class TranslationResourcesTest {
    private val resourceRoot = File("src/main/res")

    @Test
    fun translationDirectoriesMatchLanguageOptionsAndNamesAreDistinct() {
        val directories = translationDirectories()
        val names = directories.associate { directory ->
            translationCode(directory) to readTranslation(directory).getValue("language_name")
        }

        assertEquals(LANGUAGE_OPTIONS.map { it.code }.toSet(), names.keys)
        assertEquals(directories.size, names.size)
        assertEquals(names.size, names.values.toSet().size)
        assertTrue(names.values.all { it.isNotEmpty() })
    }

    @Test
    fun translationKeysAndPlaceholdersMatchEnglish() {
        val english = readTranslation(File(resourceRoot, "values"))
        assertEquals(setOf("%1\$d"), placeholders(english.getValue("usage_core_label")))
        assertEquals(
            setOf("%1\$s", "%%"),
            placeholders(english.getValue("usage_percent"))
        )
        assertEquals(
            setOf("%1\$d", "%2\$d", "%3\$d"),
            placeholders(english.getValue("usage_uptime_days"))
        )
        assertEquals(
            setOf("%1\$d", "%2\$d"),
            placeholders(english.getValue("usage_uptime_hours"))
        )
        assertEquals(setOf("%1\$d"), placeholders(english.getValue("usage_uptime_minutes")))

        translationDirectories().forEach { directory ->
            val translated = readTranslation(directory)
            assertEquals(english.keys, translated.keys)
            english.forEach { (key, value) ->
                assertEquals(placeholders(value), placeholders(translated.getValue(key)))
            }
        }
    }

    @Test
    fun nightDirectoryWithoutStringsIsIgnored() {
        val night = File(resourceRoot, "values-night")
        assertTrue(night.isDirectory)
        assertFalse(File(night, "strings.xml").exists())
        assertEquals(
            LANGUAGE_OPTIONS.map { it.code }.toSet(),
            translationDirectories().map { translationCode(it) }.toSet()
        )
        translationDirectories().forEach { readTranslation(it) }
    }

    @Test
    fun planHistoryResourcesExistInBothLanguages() {
        val english = readTranslation(File(resourceRoot, "values"))
        val polish = readTranslation(File(resourceRoot, "values-pl"))
        val expectedKeys = setOf(
            "plan_history_back",
            "plan_history_empty",
            "plan_history_error",
            "plan_history_open",
            "plan_history_rejected",
            "plan_history_retry",
            "plan_history_title",
            "plan_history_unavailable"
        )

        assertEquals(
            expectedKeys,
            english.keys.filter { it.startsWith("plan_history_") }.toSet()
        )
        assertEquals(
            expectedKeys,
            polish.keys.filter { it.startsWith("plan_history_") }.toSet()
        )
        assertEquals("rejected", english.getValue("plan_history_rejected"))
        assertEquals(english.keys, polish.keys)
    }

    private fun translationDirectories(): List<File> =
        requireNotNull(resourceRoot.listFiles()) { "Missing resource directory" }
            .filter {
                it.isDirectory && (it.name == "values" ||
                    (it.name.startsWith("values-") && it.name != "values-night"))
            }
            .sortedBy { it.name }

    private fun translationCode(directory: File): String =
        if (directory.name == "values") "en" else directory.name.removePrefix("values-")

    private fun readTranslation(directory: File): Map<String, String> {
        val document = DocumentBuilderFactory.newInstance()
            .newDocumentBuilder()
            .parse(File(directory, "strings.xml"))
        val nodes = document.getElementsByTagName("string")
        return (0 until nodes.length).associate { index ->
            val element = nodes.item(index) as Element
            element.getAttribute("name") to element.textContent
        }
    }

    private fun placeholders(value: String): Set<String> =
        Regex("%(?:\\d+\\$)?[a-zA-Z%]").findAll(value).map { it.value }.toSet()
}
