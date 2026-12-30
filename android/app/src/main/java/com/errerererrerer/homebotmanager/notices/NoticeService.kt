package com.errerererrerer.homebotmanager.notices

import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.errerererrerer.homebotmanager.AppContainer
import com.errerererrerer.homebotmanager.HomeBotManagerApplication
import com.errerererrerer.homebotmanager.pairing.Pairing
import com.errerererrerer.homebotmanager.pairing.PairingStatus
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

class NoticeService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val homeBotManagerApplication: HomeBotManagerApplication by lazy { application as HomeBotManagerApplication }
    private val container: AppContainer
        get() = homeBotManagerApplication.container
    private val notifier: Notifier by lazy { Notifier(applicationContext) }
    private val wakeLock: PowerManager.WakeLock by lazy {
        val powerManager = getSystemService(Context.POWER_SERVICE) as PowerManager
        powerManager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "homebotmanager:notice-watcher").apply {
            setReferenceCounted(false)
        }
    }
    private var pairingJob: Job? = null
    private var watcherJob: Job? = null
    private var watcherDeviceId: String? = null

    companion object {
        fun start(context: Context) {
            ContextCompat.startForegroundService(
                context,
                Intent(context, NoticeService::class.java)
            )
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, NoticeService::class.java))
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        notifier.createChannels()
        val foregroundType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        } else {
            0
        }
        try {
            ServiceCompat.startForeground(
                this,
                Notifier.WATCHING_NOTIFICATION_ID,
                notifier.watching(),
                foregroundType
            )
        } catch (_: IllegalStateException) {
            stopSelf()
            return START_STICKY
        }
        if (pairingJob == null) {
            pairingJob = scope.launch {
                homeBotManagerApplication.loadPairing()
                container.pairingService.status.collect { status ->
                    when (status) {
                        PairingStatus.Loading -> {
                            watcherJob?.cancel()
                            watcherJob = null
                            watcherDeviceId = null
                        }
                        PairingStatus.NotPaired -> stopSelf()
                        is PairingStatus.Active -> {
                            if (!container.noticeStore.enabled()) {
                                stopSelf()
                            } else {
                                startWatcher(status.pairing)
                            }
                        }
                    }
                }
            }
        }
        return START_STICKY
    }

    private fun startWatcher(pairing: Pairing) {
        if (watcherJob?.isActive == true && watcherDeviceId == pairing.deviceId) return
        watcherJob?.cancel()
        watcherDeviceId = pairing.deviceId
        val client = container.signedClient(pairing, 150_000)
        val watcher = NoticeWatcher(
            store = container.noticeStore,
            post = { body ->
                wakeLock.acquire(10_000L)
                val result = client.post("/v1/notices", body)
                wakeLock.acquire(10_000L)
                result
            },
            show = { notices -> showNotices(notices) }
        )
        watcherJob = scope.launch { watcher.run() }
    }

    private suspend fun showNotices(notices: List<Notice>) {
        if (container.appVisible.value) return
        val labels = container.botListStore.load().associate { it.name to it.label }
        notices.forEach { notice ->
            if (!container.appVisible.value) {
                notifier.show(notice, labels[notice.bot] ?: notice.bot)
            }
        }
    }

    override fun onDestroy() {
        pairingJob?.cancel()
        watcherJob?.cancel()
        scope.cancel()
        if (wakeLock.isHeld) wakeLock.release()
        super.onDestroy()
    }
}

class NoticeStartReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED &&
            intent.action != Intent.ACTION_MY_PACKAGE_REPLACED
        ) return
        val pendingResult = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                val application = context.applicationContext as HomeBotManagerApplication
                if (application.container.noticeStore.enabled()) {
                    try {
                        NoticeService.start(context)
                    } catch (_: IllegalStateException) {
                        // HomeScreen starts the service when the app is opened.
                    }
                }
            } finally {
                pendingResult.finish()
            }
        }
    }
}
