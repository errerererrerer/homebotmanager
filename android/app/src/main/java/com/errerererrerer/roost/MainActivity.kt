package com.errerererrerer.roost

import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.layout.fillMaxSize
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
import com.errerererrerer.roost.R
import com.errerererrerer.roost.home.HomeScreen
import com.errerererrerer.roost.language.LanguageOption
import com.errerererrerer.roost.notices.Notifier
import com.errerererrerer.roost.notices.parseNoticeTarget
import com.errerererrerer.roost.pairing.PairingScreen
import com.errerererrerer.roost.pairing.PairingStatus
import com.errerererrerer.roost.pairing.PairingViewModel
import com.errerererrerer.roost.share.ShareDialog
import com.errerererrerer.roost.share.ShareViewModel
import com.errerererrerer.roost.share.sharedContentFromIntent
import com.errerererrerer.roost.theme.AppearanceOption
import com.errerererrerer.roost.theme.RoostTheme
import kotlinx.coroutines.launch

class MainActivity : FragmentActivity() {
    private val roostApplication: RoostApplication by lazy { application as RoostApplication }
    private val container: AppContainer
        get() = roostApplication.container
    private val pairingViewModel: PairingViewModel by viewModels {
        object : ViewModelProvider.Factory {
            override fun <T : ViewModel> create(modelClass: Class<T>): T =
                requireNotNull(modelClass.cast(PairingViewModel(container.pairingService, Build.MODEL)))
        }
    }
    private val shareViewModel: ShareViewModel by viewModels()

    override fun attachBaseContext(newBase: Context) {
        val container = (newBase.applicationContext as RoostApplication).container
        super.attachBaseContext(
            container.appearanceManager.themedContext(
                newBase,
                container.languageManager.current.value.locale
            )
        )
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) {
            readIntent(intent)
        }
        val barColor = getColor(R.color.roost_background)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.auto(barColor, barColor),
            navigationBarStyle = SystemBarStyle.auto(barColor, barColor)
        )
        if (savedInstanceState == null || !roostApplication.isPairingRead) {
            roostApplication.loadPairing()
        }
        setContent {
            RoostTheme {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.background
                ) {
                    Surface(modifier = Modifier.safeDrawingPadding()) {
                        val status by container.pairingService.status.collectAsStateWithLifecycle()
                        val formState by pairingViewModel.state.collectAsStateWithLifecycle()
                        val sharedContent = shareViewModel.content.collectAsStateWithLifecycle().value
                        when (val currentStatus = status) {
                            PairingStatus.Loading -> CircularProgressIndicator()
                            PairingStatus.NotPaired -> PairingScreen(
                                languageManager = container.languageManager,
                                onLanguageChange = ::onLanguageChange,
                                state = formState,
                                onAddressChange = pairingViewModel::setAddress,
                                onCodeChange = pairingViewModel::setCode,
                                onPair = pairingViewModel::pair
                            )
                            is PairingStatus.Active -> {
                                HomeScreen(
                                    pairing = currentStatus.pairing,
                                    languageManager = container.languageManager,
                                    onLanguageChange = ::onLanguageChange,
                                    appearanceManager = container.appearanceManager,
                                    onAppearanceChange = ::onAppearanceChange,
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
    }

    private fun onLanguageChange(option: LanguageOption) {
        lifecycleScope.launch {
            container.languageManager.select(option)
            recreate()
        }
    }

    private fun onAppearanceChange(option: AppearanceOption) {
        lifecycleScope.launch {
            container.appearanceManager.select(option)
            recreate()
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
