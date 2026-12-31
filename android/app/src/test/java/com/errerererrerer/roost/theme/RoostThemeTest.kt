package com.errerererrerer.roost.theme

import androidx.compose.material3.ColorScheme
import androidx.compose.material3.Typography
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.sp
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.w3c.dom.Element

class RoostThemeTest {
    private val resourceRoot = File("src/main/res")

    @Test
    fun colorSchemeUsesPaletteForCoreRoles() {
        schemes().forEach { (palette, scheme) ->
            assertEquals(palette.primary, scheme.primary)
            assertEquals(palette.tertiary, scheme.tertiary)
            assertEquals(palette.error, scheme.error)
            assertEquals(palette.secondaryText, scheme.onSurfaceVariant)
            assertEquals(palette.bubble, scheme.surfaceVariant)
            assertEquals(palette.card, scheme.surfaceContainer)
            assertEquals(palette.outline, scheme.outlineVariant)
            assertEquals(palette.background, scheme.background)
            assertEquals(palette.background, scheme.surface)
            assertEquals(palette.text, scheme.onBackground)
            assertEquals(palette.text, scheme.onSurface)
            assertEquals(palette.onPrimary, scheme.onPrimary)
        }
    }

    @Test
    fun everyColorSchemeRoleUsesPaletteColors() {
        schemes().forEach { (palette, scheme) ->
            assertEquals(paletteColors(palette).toSet(), colorRoles(scheme).toSet())
            assertEquals(Color.Black, scheme.scrim)
        }
    }

    @Test
    fun textAndAccentContrastMeetsMinimum() {
        schemes().forEach { (_, scheme) ->
            val backgrounds = listOf(scheme.background, scheme.surfaceContainer, scheme.surfaceVariant)
            val foregrounds = listOf(scheme.onBackground, scheme.onSurface, scheme.onSurfaceVariant)
            foregrounds.forEach { foreground ->
                backgrounds.forEach { background ->
                    assertTrue(contrast(foreground, background) >= 4.5)
                }
            }
            val accents = listOf(scheme.primary, scheme.tertiary, scheme.error)
            accents.forEach { accent ->
                listOf(scheme.background, scheme.surfaceContainer).forEach { background ->
                    assertTrue(contrast(accent, background) >= 4.5)
                }
            }
            assertTrue(contrast(scheme.onPrimary, scheme.primary) >= 4.5)
        }
    }

    @Test
    fun typographyUsesSerifForHeadlineSmallAndTitleLarge() {
        assertEquals(FontFamily.Serif, RoostTypography.headlineSmall.fontFamily)
        assertEquals(FontFamily.Serif, RoostTypography.titleLarge.fontFamily)
        val defaultTypography = Typography()
        val systemStyles = listOf(
            RoostTypography.displayLarge to defaultTypography.displayLarge,
            RoostTypography.displayMedium to defaultTypography.displayMedium,
            RoostTypography.displaySmall to defaultTypography.displaySmall,
            RoostTypography.headlineLarge to defaultTypography.headlineLarge,
            RoostTypography.headlineMedium to defaultTypography.headlineMedium,
            RoostTypography.titleMedium to defaultTypography.titleMedium,
            RoostTypography.titleSmall to defaultTypography.titleSmall,
            RoostTypography.bodyLarge to defaultTypography.bodyLarge,
            RoostTypography.bodyMedium to defaultTypography.bodyMedium,
            RoostTypography.bodySmall to defaultTypography.bodySmall,
            RoostTypography.labelLarge to defaultTypography.labelLarge,
            RoostTypography.labelMedium to defaultTypography.labelMedium,
            RoostTypography.labelSmall to defaultTypography.labelSmall
        )
        systemStyles.forEach { (actual, expected) ->
            assertEquals(expected.fontFamily, actual.fontFamily)
        }
    }

    @Test
    fun replyTextStyleUsesSerifAndExpectedSize() {
        assertEquals(FontFamily.Serif, replyTextStyle.fontFamily)
        assertEquals(17.sp, replyTextStyle.fontSize)
        assertEquals(26.sp, replyTextStyle.lineHeight)
    }

    private fun contrast(first: Color, second: Color): Double {
        val firstLuminance = luminance(first)
        val secondLuminance = luminance(second)
        val lighter = maxOf(firstLuminance, secondLuminance)
        val darker = minOf(firstLuminance, secondLuminance)
        return (lighter + 0.05) / (darker + 0.05)
    }

    private fun luminance(color: Color): Double {
        val red = linear(color.red)
        val green = linear(color.green)
        val blue = linear(color.blue)
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue
    }

    private fun linear(component: Float): Double {
        val value = component.toDouble()
        return if (value <= 0.04045) value / 12.92 else ((value + 0.055) / 1.055).let { Math.pow(it, 2.4) }
    }

    private fun schemes(): List<Pair<RoostPalette, ColorScheme>> = listOf(false, true).map { dark ->
        val palette = readPalette(if (dark) "values-night" else "values")
        palette to roostColorScheme(palette, dark)
    }

    private fun readPalette(directory: String): RoostPalette {
        val colors = readColors(File(resourceRoot, directory))
        return RoostPalette(
            background = color(colors.getValue("roost_background")),
            card = color(colors.getValue("roost_card")),
            bubble = color(colors.getValue("roost_bubble")),
            text = color(colors.getValue("roost_text")),
            secondaryText = color(colors.getValue("roost_text_secondary")),
            outline = color(colors.getValue("roost_outline")),
            primary = color(colors.getValue("roost_primary")),
            onPrimary = color(colors.getValue("roost_on_primary")),
            tertiary = color(colors.getValue("roost_tertiary")),
            error = color(colors.getValue("roost_error"))
        )
    }

    private fun readColors(directory: File): Map<String, String> {
        val document = DocumentBuilderFactory.newInstance().newDocumentBuilder()
            .parse(File(directory, "styles.xml"))
        val nodes = document.getElementsByTagName("color")
        return (0 until nodes.length).associate { index ->
            val element = nodes.item(index) as Element
            element.getAttribute("name") to element.textContent
        }
    }

    private fun color(hex: String): Color =
        Color(0xFF000000L or hex.removePrefix("#").toLong(16))

    private fun paletteColors(palette: RoostPalette): List<Color> = listOf(
        palette.background, palette.card, palette.bubble, palette.text, palette.secondaryText,
        palette.outline, palette.primary, palette.onPrimary, palette.tertiary, palette.error
    )

    private fun colorRoles(scheme: ColorScheme): List<Color> = listOf(
        scheme.primary, scheme.onPrimary, scheme.primaryContainer, scheme.onPrimaryContainer,
        scheme.inversePrimary, scheme.secondary, scheme.onSecondary, scheme.secondaryContainer,
        scheme.onSecondaryContainer, scheme.tertiary, scheme.onTertiary, scheme.tertiaryContainer,
        scheme.onTertiaryContainer, scheme.background, scheme.onBackground, scheme.surface,
        scheme.onSurface, scheme.surfaceVariant, scheme.onSurfaceVariant, scheme.surfaceTint,
        scheme.inverseSurface, scheme.inverseOnSurface, scheme.error, scheme.onError,
        scheme.errorContainer, scheme.onErrorContainer, scheme.outline, scheme.outlineVariant,
        scheme.surfaceBright, scheme.surfaceDim, scheme.surfaceContainer, scheme.surfaceContainerHigh,
        scheme.surfaceContainerHighest, scheme.surfaceContainerLow, scheme.surfaceContainerLowest,
        scheme.primaryFixed, scheme.primaryFixedDim, scheme.onPrimaryFixed, scheme.onPrimaryFixedVariant,
        scheme.secondaryFixed, scheme.secondaryFixedDim, scheme.onSecondaryFixed,
        scheme.onSecondaryFixedVariant, scheme.tertiaryFixed, scheme.tertiaryFixedDim,
        scheme.onTertiaryFixed, scheme.onTertiaryFixedVariant
    )
}
