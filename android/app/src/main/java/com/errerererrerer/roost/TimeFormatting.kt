package com.errerererrerer.roost

import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.util.Locale

fun formatDateText(epochSeconds: Long, locale: Locale, zone: ZoneId): String =
    DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM)
        .withLocale(locale)
        .withZone(zone)
        .format(Instant.ofEpochSecond(epochSeconds))

fun formatTimeText(epochSeconds: Long, locale: Locale, zone: ZoneId): String =
    DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT)
        .withLocale(locale)
        .withZone(zone)
        .format(Instant.ofEpochSecond(epochSeconds))

fun formatDateTimeText(epochSeconds: Long, locale: Locale, zone: ZoneId): String =
    DateTimeFormatter.ofLocalizedDateTime(FormatStyle.SHORT)
        .withLocale(locale)
        .withZone(zone)
        .format(Instant.ofEpochSecond(epochSeconds))

data class DurationParts(
    val days: Long,
    val hours: Long,
    val minutes: Long
)

fun durationParts(seconds: Long, includeDays: Boolean = false): DurationParts {
    val totalMinutes = seconds.coerceAtLeast(0L) / 60L
    return if (includeDays) {
        DurationParts(
            days = totalMinutes / (24L * 60L),
            hours = (totalMinutes / 60L) % 24L,
            minutes = totalMinutes % 60L
        )
    } else {
        DurationParts(days = 0, hours = totalMinutes / 60L, minutes = totalMinutes % 60L)
    }
}
