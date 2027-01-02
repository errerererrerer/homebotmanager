package com.errerererrerer.roost.notices

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.errerererrerer.roost.MainActivity
import com.errerererrerer.roost.R
import com.errerererrerer.roost.language.LanguageManager

class Notifier(
    private val context: Context,
    private val languageManager: LanguageManager
) {
    companion object {
        const val EXTRA_TARGET: String = "com.errerererrerer.roost.notices.EXTRA_TARGET"
        const val WATCHING_NOTIFICATION_ID: Int = 1
        const val CHANNEL_WATCH = "watch"
        private const val CHANNEL_REPLIES = "replies"
        private const val CHANNEL_ORDERS = "orders"
        private const val REPLY_NOTIFICATION_ID = 2
        private const val ORDER_NOTIFICATION_ID = 3
    }

    fun createChannels() {
        val localizedContext = languageManager.localizedContext(context)
        val manager = localizedContext.getSystemService(
            Context.NOTIFICATION_SERVICE
        ) as NotificationManager
        val channels = listOf(
            updateChannel(
                manager,
                CHANNEL_WATCH,
                localizedContext.getString(R.string.notice_channel_watch),
                NotificationManager.IMPORTANCE_LOW
            ),
            updateChannel(
                manager,
                CHANNEL_REPLIES,
                localizedContext.getString(R.string.notice_channel_replies),
                NotificationManager.IMPORTANCE_HIGH
            ),
            updateChannel(
                manager,
                CHANNEL_ORDERS,
                localizedContext.getString(R.string.notice_channel_orders),
                NotificationManager.IMPORTANCE_HIGH
            )
        )
        manager.createNotificationChannels(channels)
    }

    private fun updateChannel(
        manager: NotificationManager,
        id: String,
        name: String,
        importance: Int
    ): NotificationChannel {
        val existing = manager.getNotificationChannel(id)
        if (existing == null) return NotificationChannel(id, name, importance)
        existing.name = name
        return existing
    }

    fun watching(state: NoticeConnectionState): Notification {
        val localizedContext = languageManager.localizedContext(context)
        val intent = Intent(localizedContext, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pendingIntent = PendingIntent.getActivity(
            localizedContext,
            WATCHING_NOTIFICATION_ID,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val textResource = when (state) {
            NoticeConnectionState.CONNECTING -> R.string.notice_connecting
            NoticeConnectionState.CONNECTED -> R.string.notice_connected
            NoticeConnectionState.DISCONNECTED -> R.string.notice_disconnected
        }
        return NotificationCompat.Builder(localizedContext, CHANNEL_WATCH)
            .setSmallIcon(R.drawable.ic_tab_chat)
            .setContentTitle(localizedContext.getString(R.string.notice_channel_watch))
            .setContentText(localizedContext.getString(textResource))
            .setContentIntent(pendingIntent)
            .setOngoing(false)
            .setSilent(true)
            .setVisibility(NotificationCompat.VISIBILITY_SECRET)
            .setOnlyAlertOnce(true)
            .build()
    }

    fun canNotify(): Boolean {
        if (!NotificationManagerCompat.from(context).areNotificationsEnabled()) return false
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
    }

    fun show(notice: Notice, botLabel: String) {
        if (!canNotify()) return
        val localizedContext = languageManager.localizedContext(context)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(
                localizedContext,
                Manifest.permission.POST_NOTIFICATIONS
            ) != PackageManager.PERMISSION_GRANTED
        ) return
        val target = notice.target() ?: return
        val isOrder = when (notice.kind) {
            NoticeKind.REPLY, NoticeKind.REPLY_FAILED, NoticeKind.MESSAGE -> false
            NoticeKind.DECISION_WAITING,
            NoticeKind.ORDER_FINISHED,
            NoticeKind.ORDER_LOST -> true
        }
        val title = when (notice.kind) {
            NoticeKind.REPLY, NoticeKind.MESSAGE -> botLabel
            NoticeKind.REPLY_FAILED -> localizedContext.getString(R.string.notice_reply_failed, botLabel)
            NoticeKind.DECISION_WAITING -> localizedContext.getString(R.string.notice_decision_waiting)
            NoticeKind.ORDER_FINISHED -> localizedContext.getString(R.string.notice_order_finished)
            NoticeKind.ORDER_LOST -> localizedContext.getString(R.string.notice_order_lost)
        }
        val content = if (isOrder && notice.text.isEmpty()) notice.id else notice.text
        val encodedTarget = target.encode()
        val intent = Intent(localizedContext, MainActivity::class.java).apply {
            action = "com.errerererrerer.roost.notices.action.$encodedTarget"
            putExtra(EXTRA_TARGET, encodedTarget)
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pendingIntent = PendingIntent.getActivity(
            localizedContext,
            encodedTarget.hashCode(),
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val notificationBuilder = NotificationCompat.Builder(
            localizedContext,
            if (isOrder) CHANNEL_ORDERS else CHANNEL_REPLIES
        )
            .setSmallIcon(R.drawable.ic_tab_chat)
            .setContentTitle(title)
            .setContentText(content)
            .setStyle(NotificationCompat.BigTextStyle().bigText(content))
            .setContentIntent(pendingIntent)
            .setAutoCancel(true)
        if (notice.kind == NoticeKind.MESSAGE) {
            notificationBuilder.setOnlyAlertOnce(true)
        }
        val notification = notificationBuilder.build()
        val notificationId = if (isOrder) ORDER_NOTIFICATION_ID else REPLY_NOTIFICATION_ID
        val tag = if (isOrder) notice.id else notice.bot
        NotificationManagerCompat.from(localizedContext).notify(tag, notificationId, notification)
    }

    fun cancelReply(bot: String) {
        NotificationManagerCompat.from(context).cancel(bot, REPLY_NOTIFICATION_ID)
    }
}
