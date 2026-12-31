package com.errerererrerer.roost.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.text.selection.LocalTextSelectionColors
import androidx.compose.foundation.text.selection.TextSelectionColors
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.colorResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.sp
import com.errerererrerer.roost.R

data class RoostPalette(
    val background: Color,
    val card: Color,
    val bubble: Color,
    val text: Color,
    val secondaryText: Color,
    val outline: Color,
    val primary: Color,
    val onPrimary: Color,
    val tertiary: Color,
    val error: Color
)

fun roostColorScheme(palette: RoostPalette, dark: Boolean): ColorScheme {
    val base = if (dark) darkColorScheme() else lightColorScheme()
    return base.copy(
        primary = palette.primary,
        onPrimary = palette.onPrimary,
        primaryContainer = palette.bubble,
        onPrimaryContainer = palette.text,
        inversePrimary = palette.bubble,
        secondary = palette.primary,
        onSecondary = palette.onPrimary,
        secondaryContainer = palette.bubble,
        onSecondaryContainer = palette.text,
        tertiary = palette.tertiary,
        onTertiary = palette.onPrimary,
        tertiaryContainer = palette.bubble,
        onTertiaryContainer = palette.text,
        background = palette.background,
        onBackground = palette.text,
        surface = palette.background,
        onSurface = palette.text,
        surfaceVariant = palette.bubble,
        onSurfaceVariant = palette.secondaryText,
        surfaceTint = palette.primary,
        inverseSurface = palette.text,
        inverseOnSurface = palette.background,
        error = palette.error,
        onError = palette.onPrimary,
        errorContainer = palette.bubble,
        onErrorContainer = palette.text,
        outline = palette.outline,
        outlineVariant = palette.outline,
        scrim = Color.Black,
        surfaceBright = palette.card,
        surfaceDim = palette.background,
        surfaceContainer = palette.card,
        surfaceContainerHigh = palette.card,
        surfaceContainerHighest = palette.bubble,
        surfaceContainerLow = palette.background,
        surfaceContainerLowest = palette.card,
        primaryFixed = palette.bubble,
        primaryFixedDim = palette.bubble,
        onPrimaryFixed = palette.text,
        onPrimaryFixedVariant = palette.secondaryText,
        secondaryFixed = palette.bubble,
        secondaryFixedDim = palette.bubble,
        onSecondaryFixed = palette.text,
        onSecondaryFixedVariant = palette.secondaryText,
        tertiaryFixed = palette.bubble,
        tertiaryFixedDim = palette.bubble,
        onTertiaryFixed = palette.text,
        onTertiaryFixedVariant = palette.secondaryText
    )
}

private val defaultTypography = Typography()

val RoostTypography = defaultTypography.copy(
    headlineSmall = defaultTypography.headlineSmall.copy(fontFamily = FontFamily.Serif),
    titleLarge = defaultTypography.titleLarge.copy(fontFamily = FontFamily.Serif)
)

val replyTextStyle = TextStyle(
    fontFamily = FontFamily.Serif,
    fontSize = 17.sp,
    lineHeight = 26.sp
)

@Composable
fun RoostTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    val palette = RoostPalette(
        background = colorResource(R.color.roost_background),
        card = colorResource(R.color.roost_card),
        bubble = colorResource(R.color.roost_bubble),
        text = colorResource(R.color.roost_text),
        secondaryText = colorResource(R.color.roost_text_secondary),
        outline = colorResource(R.color.roost_outline),
        primary = colorResource(R.color.roost_primary),
        onPrimary = colorResource(R.color.roost_on_primary),
        tertiary = colorResource(R.color.roost_tertiary),
        error = colorResource(R.color.roost_error)
    )
    val scheme = roostColorScheme(palette, dark)
    val selectionColors = TextSelectionColors(
        handleColor = scheme.primary,
        backgroundColor = scheme.primary.copy(alpha = 0.3f)
    )
    CompositionLocalProvider(LocalTextSelectionColors provides selectionColors) {
        MaterialTheme(
            colorScheme = scheme,
            typography = RoostTypography,
            content = content
        )
    }
}
