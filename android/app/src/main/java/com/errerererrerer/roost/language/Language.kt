package com.errerererrerer.roost.language

import java.util.Locale

data class LanguageOption(val code: String) {
    val locale: Locale
        get() = Locale.forLanguageTag(code)
}

val LANGUAGE_OPTIONS = listOf(
    LanguageOption("en"),
    LanguageOption("pl")
)

fun languageForCode(code: String?): LanguageOption =
    LANGUAGE_OPTIONS.firstOrNull { it.code == code } ?: LANGUAGE_OPTIONS.first { it.code == "en" }
