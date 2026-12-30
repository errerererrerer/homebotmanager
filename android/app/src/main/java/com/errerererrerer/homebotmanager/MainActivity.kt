package com.errerererrerer.homebotmanager

import android.content.Intent
import android.os.Build
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import com.errerererrerer.homebotmanager.home.HomeScreen
import com.errerererrerer.homebotmanager.notices.Notifier
import com.errerererrerer.homebotmanager.notices.parseNoticeTarget
import com.errerererrerer.homebotmanager.pairing.PairingScreen
import com.errerererrerer.homebotmanager.pairing.PairingStatus
import com.errerererrerer.homebotmanager.pairing.PairingViewModel
import com.errerererrerer.homebotmanager.share.ShareDialog
import com.errerererrerer.homebotmanager.share.ShareViewModel
import com.errerererrerer.homebotmanager.share.sharedContentFromIntent
import kotlinx.coroutines.launch

class MainActivity : FragmentActivity() {
    private val homeBotManagerApplication: HomeBotManagerApplication by lazy { application as HomeBotManagerApplication }
    private val container: AppContainer
        get() = homeBotManagerApplication.container
    private val pairingViewModel: PairingViewModel by viewModels {
        object : ViewModelProvider.Factory {
            override fun <T : ViewModel> create(modelClass: Class<T>): T =
                requireNotNull(modelClass.cast(PairingViewModel(container.pairingService, Build.MODEL)))
        }
    }
    private val shareViewModel: ShareViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) {
            readIntent(intent)
        }
        enableEdgeToEdge()
        if (savedInstanceState == null || !homeBotManagerApplication.isPairingRead) {
            homeBotManagerApplication.loadPairing()
        }
        setContent {
            MaterialTheme {
                Surface(modifier = Modifier.safeDrawingPadding()) {
                    val status by container.pairingService.status.collectAsStateWithLifecycle()
                    val formState by pairingViewModel.state.collectAsStateWithLifecycle()
                    val sharedContent = shareViewModel.content.collectAsStateWithLifecycle().value
                    when (val currentStatus = status) {
                        PairingStatus.Loading -> CircularProgressIndicator()
                        PairingStatus.NotPaired -> PairingScreen(
                            state = formState,
                            onAddressChange = pairingViewModel::setAddress,
                            onCodeChange = pairingViewModel::setCode,
                            onPair = pairingViewModel::pair
                        )
                        is PairingStatus.Active -> {
                            HomeScreen(
                                pairing = currentStatus.pairing,
                                container = container,
                                activity = this@MainActivity,
                                onUnpair = {
                                    lifecycleScope.launch { container.unpair() }
                                }
                            )
                            if (sharedContent != null) {
                                ShareDialog(
                                    pairing = currentStatus.pairing,
                                    container = container,
                                    content = sharedContent,
                                    onDone = { shareViewModel.content.value = null }
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        container.appVisible.value = true
    }

    override fun onStop() {
        container.appVisible.value = false
        super.onStop()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        readIntent(intent)
    }

    private fun readIntent(intent: Intent?) {
        readNoticeTarget(intent)
        sharedContentFromIntent(intent)?.let { shareViewModel.content.value = it }
    }

    private fun readNoticeTarget(intent: Intent?) {
        val target = parseNoticeTarget(intent?.getStringExtra(Notifier.EXTRA_TARGET))
        if (target != null) {
            container.noticeTarget.value = target
        }
    }
}
