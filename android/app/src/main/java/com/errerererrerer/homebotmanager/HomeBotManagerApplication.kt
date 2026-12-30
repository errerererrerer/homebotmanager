package com.errerererrerer.homebotmanager

import android.app.Application
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

class HomeBotManagerApplication : Application() {
    val container: AppContainer by lazy { AppContainer(this) }

    private val applicationScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val loadStarted = AtomicBoolean(false)
    private val pairingRead = AtomicBoolean(false)

    val isPairingRead: Boolean
        get() = pairingRead.get()

    fun loadPairing() {
        if (loadStarted.compareAndSet(false, true)) {
            applicationScope.launch {
                try {
                    container.pairingService.load()
                    pairingRead.set(true)
                } catch (e: Exception) {
                    loadStarted.set(false)
                    throw e
                }
            }
        }
    }
}
