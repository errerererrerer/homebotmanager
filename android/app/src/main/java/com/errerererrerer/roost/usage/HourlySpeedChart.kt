package com.errerererrerer.roost.usage

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.formatTimeText
import java.time.ZoneId
import java.util.Locale
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.roundToInt

private const val HOUR_SECONDS = 3600L

internal data class HourlySpeedPoint(val index: Int, val value: Double)

internal fun hourlySpeedPoints(hourly: List<HourlyResponse>): List<HourlySpeedPoint> =
    hourly.mapIndexedNotNull { index, item ->
        item.tokS?.let { value -> HourlySpeedPoint(index = index, value = value) }
    }

/** Round values for the left side, from zero to at least [maximum]. */
internal fun speedScale(maximum: Double): List<Int> {
    val smallest = (maximum / 4).coerceAtLeast(1.0)
    val power = 10.0.pow(floor(log10(smallest)))
    val step = listOf(1, 2, 5, 10).map { it * power }.first { it >= smallest }
    val count = ceil(maximum / step).toInt().coerceAtLeast(1)
    return (0..count).map { (it * step).roundToInt() }
}

/** Which hours have a label below the chart: every sixth one and the last one. */
internal fun hourLabelIndexes(count: Int): List<Int> {
    if (count <= 0) return emptyList()
    val last = count - 1
    return (0..last step 6).filter { last - it >= 4 } + last
}

/** Which labels fit side by side, each given as its left and right edge; the last one always stays. */
internal fun labelsThatFit(edges: List<Pair<Float, Float>>, gap: Float): Set<Int> {
    val kept = mutableSetOf<Int>()
    var limit = Float.POSITIVE_INFINITY
    for (index in edges.indices.reversed()) {
        val (left, right) = edges[index]
        if (right + gap <= limit) {
            kept += index
            limit = left
        }
    }
    return kept
}

/** The left edge, the right edge and the number of hours between them. */
internal data class ChartColumns(val left: Float, val right: Float, val count: Int) {
    fun x(index: Int): Float = left + index * (right - left) / (count - 1).coerceAtLeast(1)

    fun nearest(x: Float, points: List<HourlySpeedPoint>): HourlySpeedPoint? =
        points.minByOrNull { abs(x(it.index) - x) }
}

/** The box stands on the side of the point that has more room, never outside the chart. */
internal fun valueBoxLeft(pointX: Float, boxWidth: Int, width: Int, gap: Float): Int {
    val left = if (pointX < width / 2f) pointX + gap else pointX - gap - boxWidth
    return left.roundToInt().coerceIn(0, (width - boxWidth).coerceAtLeast(0))
}

@Composable
internal fun HourlySpeedChart(hourly: List<HourlyResponse>, locale: Locale) {
    val zone = ZoneId.systemDefault()
    val points = hourlySpeedPoints(hourly)
    val scale = speedScale(points.maxOfOrNull { it.value } ?: 0.0)
    val lineColor = MaterialTheme.colorScheme.primary
    val gridColor = MaterialTheme.colorScheme.outlineVariant
    val labelColor = MaterialTheme.colorScheme.onSurfaceVariant
    val labelStyle = MaterialTheme.typography.labelSmall.copy(color = labelColor)
    val measurer = rememberTextMeasurer()
    val scaleLabels = scale.map { measurer.measure(it.toString(), labelStyle) }
    val hourLabels = hourLabelIndexes(hourly.size).mapNotNull { index ->
        hourly[index].hourStart?.let { start ->
            index to measurer.measure(formatTimeText(start, locale, zone), labelStyle)
        }
    }
    val density = LocalDensity.current
    val gap = with(density) { 8.dp.toPx() }
    val dot = with(density) { 5.dp.toPx() }
    val chartLeft = scaleLabels.maxOf { it.size.width } + gap
    val labelHeight = scaleLabels.maxOf { it.size.height }.toFloat()

    fun columns(width: Int) = ChartColumns(chartLeft, width - dot, hourly.size)
    fun keyOf(point: HourlySpeedPoint): Long =
        hourly[point.index].hourStart ?: point.index.toLong()

    // The start of the chosen hour, so that the box stays at it when the chart moves on.
    var selectedKey by rememberSaveable { mutableStateOf<Long?>(null) }
    val selected = points.firstOrNull { keyOf(it) == selectedKey }
    val keyAt by rememberUpdatedState(
        newValue = { x: Float, width: Int ->
            columns(width).nearest(x, points)?.let { keyOf(it) }
        }
    )

    Box(
        modifier = Modifier
            .fillMaxWidth()
            .height(176.dp)
            .pointerInput(Unit) {
                detectTapGestures { position ->
                    val key = keyAt(position.x, size.width)
                    selectedKey = key.takeIf { it != selectedKey }
                }
            }
            .pointerInput(Unit) {
                // Only sideways: a finger that moves up or down still scrolls the screen.
                detectHorizontalDragGestures(
                    onDragStart = { selectedKey = keyAt(it.x, size.width) },
                    onHorizontalDrag = { change, _ ->
                        change.consume()
                        selectedKey = keyAt(change.position.x, size.width)
                    }
                )
            }
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val area = columns(size.width.roundToInt())
            val top = labelHeight / 2
            val bottom = size.height - labelHeight - gap
            fun heightOf(value: Double): Float =
                bottom - (value / scale.last()).coerceIn(0.0, 1.0).toFloat() * (bottom - top)

            for ((value, label) in scale.zip(scaleLabels)) {
                val y = heightOf(value.toDouble())
                drawLine(
                    color = gridColor,
                    start = Offset(chartLeft, y),
                    end = Offset(size.width, y),
                    strokeWidth = 1.dp.toPx()
                )
                drawText(
                    textLayoutResult = label,
                    topLeft = Offset(chartLeft - gap - label.size.width, y - label.size.height / 2f)
                )
            }
            val hourEdges = hourLabels.map { (index, label) ->
                val labelWidth = label.size.width
                val left = (area.x(index) - labelWidth / 2f)
                    .coerceIn(0f, (size.width - labelWidth).coerceAtLeast(0f))
                left to left + labelWidth
            }
            val fitting = labelsThatFit(hourEdges, gap)
            hourLabels.forEachIndexed { position, (index, label) ->
                val x = area.x(index)
                drawLine(
                    color = gridColor,
                    start = Offset(x, bottom),
                    end = Offset(x, bottom + gap / 2),
                    strokeWidth = 1.dp.toPx()
                )
                if (position in fitting) {
                    drawText(
                        textLayoutResult = label,
                        topLeft = Offset(hourEdges[position].first, size.height - label.size.height)
                    )
                }
            }
            if (selected != null) {
                val x = area.x(selected.index)
                drawLine(
                    color = labelColor,
                    start = Offset(x, top),
                    end = Offset(x, bottom),
                    strokeWidth = 1.dp.toPx()
                )
            }
            var previous: HourlySpeedPoint? = null
            for (point in points) {
                val current = Offset(area.x(point.index), heightOf(point.value))
                val prior = previous
                if (prior != null && prior.index + 1 == point.index) {
                    drawLine(
                        color = lineColor,
                        start = Offset(area.x(prior.index), heightOf(prior.value)),
                        end = current,
                        strokeWidth = 2.dp.toPx()
                    )
                }
                val radius = if (point == selected) dot else 2.5.dp.toPx()
                drawCircle(color = lineColor, center = current, radius = radius)
                previous = point
            }
        }
        if (selected != null) {
            ValueBox(
                hourStart = hourly[selected.index].hourStart,
                value = selected.value,
                locale = locale,
                zone = zone,
                modifier = Modifier.layout { measurable, constraints ->
                    val box = measurable.measure(constraints.copy(minWidth = 0, minHeight = 0))
                    val width = constraints.maxWidth
                    layout(width, box.height) {
                        box.place(valueBoxLeft(columns(width).x(selected.index), box.width, width, gap), 0)
                    }
                }
            )
        }
    }
}

@Composable
private fun ValueBox(
    hourStart: Long?,
    value: Double,
    locale: Locale,
    zone: ZoneId,
    modifier: Modifier
) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(8.dp),
        color = MaterialTheme.colorScheme.surfaceContainerHigh,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.onSurfaceVariant)
    ) {
        Column(modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp)) {
            if (hourStart != null) {
                Text(
                    text = stringResource(
                        R.string.usage_chart_hours,
                        formatTimeText(hourStart, locale, zone),
                        formatTimeText(hourStart + HOUR_SECONDS, locale, zone)
                    ),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
            Text(
                text = stringResource(R.string.usage_chart_value, formatNumber(value, locale)),
                style = MaterialTheme.typography.labelLarge
            )
        }
    }
}
