package com.errerererrerer.homebotmanager.http

import java.util.Locale

data class ServerAddress(val baseUrl: String)

private val serverAddressPattern = Regex(
    "^(?:([Hh][Tt][Tt][Pp][Ss]?)://)?([A-Za-z0-9-]+(?:\\.[A-Za-z0-9-]+)*\\.[Tt][Ss]\\.[Nn][Ee][Tt])\\.?(?::([0-9]+))?/?$"
)

private fun cleanAddress(text: String): String = buildString {
    var index = 0
    while (index < text.length) {
        val codePoint = text.codePointAt(index)
        index += Character.charCount(codePoint)
        when {
            Character.isWhitespace(codePoint) ||
                Character.isSpaceChar(codePoint) ||
                Character.isISOControl(codePoint) ||
                Character.getType(codePoint) == Character.FORMAT.toInt() -> Unit
            codePoint in 0x2010..0x2015 || codePoint == 0x2212 -> append('-')
            else -> appendCodePoint(codePoint)
        }
    }
}

fun parseServerAddress(text: String): ServerAddress? {
    val cleaned = cleanAddress(text)
    if (cleaned.isEmpty()) return null

    val match = serverAddressPattern.matchEntire(cleaned) ?: return null
    val scheme = match.groupValues[1].ifEmpty { "https" }.lowercase(Locale.ROOT)
    val host = match.groupValues[2].lowercase(Locale.ROOT)
    val portText = match.groupValues[3]
    val port = if (portText.isEmpty()) {
        null
    } else {
        portText.toIntOrNull()?.takeIf { it in 1..65535 } ?: return null
    }

    val baseUrl = buildString {
        append(scheme)
        append("://")
        append(host)
        if (port != null) {
            append(':')
            append(port)
        }
    }
    return ServerAddress(baseUrl)
}
