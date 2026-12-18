package com.openfallguard.edge.core

import java.net.URI

/**
 * Masks credentials in RTSP/HTTP URLs before logging or displaying in the UI.
 * Exact port of edge/python/app.py::mask_rtsp_url.
 */
object UrlMasker {
    fun mask(url: String): String {
        val trimmed = url.trim()
        if (trimmed.isEmpty()) return ""
        return try {
            val uri = URI(trimmed)
            val userInfo = uri.rawUserInfo
            if (userInfo.isNullOrEmpty()) {
                trimmed
            } else {
                val scheme = uri.scheme ?: "rtsp"
                val host = uri.host ?: return "***"
                val portPart = if (uri.port != -1) ":${uri.port}" else ""
                val path = uri.rawPath ?: ""
                val queryPart = if (!uri.rawQuery.isNullOrEmpty()) "?${uri.rawQuery}" else ""
                "$scheme://***:***@$host$portPart$path$queryPart"
            }
        } catch (_: Exception) {
            val atIdx = trimmed.indexOf('@')
            val schemeIdx = trimmed.indexOf("://")
            if (schemeIdx >= 0 && atIdx > schemeIdx) {
                trimmed.substring(0, schemeIdx + 3) + "***:***@" + trimmed.substring(atIdx + 1)
            } else {
                trimmed
            }
        }
    }
}
