package com.openfallguard.edge.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.openfallguard.edge.storage.SecureConfigStore

/**
 * Restarts [EdgeWatcherService] after device reboot when the user enables auto-start on boot
 * (for unattended spare phones plugged into AC power).
 */
class BootCompletedReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != Intent.ACTION_BOOT_COMPLETED) return
        val config = SecureConfigStore(context).loadConfig()
        if (config.autoStartOnBoot && config.isReadyToMonitor()) {
            EdgeWatcherService.start(context)
        }
    }
}
