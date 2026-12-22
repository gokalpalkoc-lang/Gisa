package com.gisa.app

import android.Manifest
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.getValue
import androidx.compose.ui.graphics.Color
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.gisa.app.ui.MissionScreen
import com.gisa.app.ui.PairScreen
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions

private val permissions =
    if (Build.VERSION.SDK_INT >= 31) arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
    else arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)

class MainActivity : ComponentActivity() {
    private val model: MainViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            val ui by model.ui.collectAsStateWithLifecycle()
            val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { granted ->
                if (granted.values.all { it }) model.connect() else model.fail("Bluetooth permission is needed to reach the sub")
            }
            val scan = rememberLauncherForActivityResult(ScanContract()) { it.contents?.let { code -> model.pair(code) } }
            val dark = isSystemInDarkTheme()
            MaterialTheme(
                if (dark) darkColorScheme(primary = Color(0xFF8CCDE6)) else lightColorScheme(primary = Color(0xFF0B4F6C)),
            ) {
                Surface {
                    if (ui.pairedName == null) {
                        PairScreen(
                            ui.problems,
                            onScan = {
                                scan.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setPrompt("Scan the code on the hull").setBeepEnabled(false))
                            },
                            onCode = model::pair,
                        )
                    } else {
                        MissionScreen(ui, model, connect = { if (model.needsBluetooth) ask.launch(permissions) else model.connect() })
                    }
                }
            }
        }
    }
}
