package com.openfallguard.edge.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.openfallguard.edge.core.WatcherConfig
import com.openfallguard.edge.service.EdgeWatcherService
import com.openfallguard.edge.service.WatcherState
import com.openfallguard.edge.storage.SecureConfigStore

class MainActivity : ComponentActivity() {

    private val notificationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { /* Service runs even if notification permission is denied, though notification may be hidden */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestNotificationPermissionIfNeeded()

        setContent {
            MaterialTheme {
                OpenFallGuardEdgeApp(
                    onOpenBatterySettings = { openBatteryOptimizationSettings() },
                )
            }
        }
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
    }

    private fun openBatteryOptimizationSettings() {
        val pm = getSystemService(POWER_SERVICE) as PowerManager
        val intent = if (!pm.isIgnoringBatteryOptimizations(packageName)) {
            Intent(
                Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                Uri.parse("package:$packageName"),
            )
        } else {
            Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
        }
        try {
            startActivity(intent)
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_SETTINGS))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun OpenFallGuardEdgeApp(
    onOpenBatterySettings: () -> Unit,
) {
    val context = LocalContext.current
    val store = remember { SecureConfigStore(context) }
    var config by remember { mutableStateOf(store.loadConfig()) }
    var selectedTab by rememberSaveable { mutableIntStateOf(0) }
    val uiState by WatcherState.state.collectAsStateWithLifecycle()

    val saveConfig: (WatcherConfig) -> Unit = { updated ->
        config = updated
        store.saveConfig(updated)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Text(
                        text = "OpenFallGuard Edge",
                        fontWeight = FontWeight.SemiBold,
                    )
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = MaterialTheme.colorScheme.primaryContainer,
                    titleContentColor = MaterialTheme.colorScheme.onPrimaryContainer,
                ),
            )
        },
        bottomBar = {
            NavigationBar {
                NavigationBarItem(
                    selected = selectedTab == 0,
                    onClick = { selectedTab = 0 },
                    icon = { Text(text = if (uiState.isRunning) "●" else "○") },
                    label = { Text("Dashboard") },
                )
                NavigationBarItem(
                    selected = selectedTab == 1,
                    onClick = { selectedTab = 1 },
                    icon = { Text("⚙") },
                    label = { Text("Setup") },
                )
                NavigationBarItem(
                    selected = selectedTab == 2,
                    onClick = { selectedTab = 2 },
                    icon = { Text("≡") },
                    label = { Text("Tuning") },
                )
            }
        },
    ) { innerPadding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            when (selectedTab) {
                0 -> DashboardScreen(
                    uiState = uiState,
                    config = config,
                    onStartMonitoring = { EdgeWatcherService.start(context) },
                    onStopMonitoring = { EdgeWatcherService.stop(context) },
                    onOpenSetup = { selectedTab = 1 },
                    onOpenBatterySettings = onOpenBatterySettings,
                )
                1 -> SetupScreen(
                    config = config,
                    onSaveConfig = saveConfig,
                )
                2 -> TuningScreen(
                    config = config,
                    onSaveConfig = saveConfig,
                )
            }
        }
    }
}
