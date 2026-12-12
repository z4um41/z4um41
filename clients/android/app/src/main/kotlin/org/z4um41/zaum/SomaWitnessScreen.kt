package org.z4um41.zaum

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

@Composable
fun SomaWitnessScreen(appState: AppState) {
    val deviceId by appState.deviceId.collectAsState()
    val chainState by appState.chainState.collectAsState()
    val somaLatest by appState.somaLatest.collectAsState()
    val sample by appState.latestSensorSample.collectAsState()
    val statusMessage by appState.statusMessage.collectAsState()
    val errorMessage by appState.errorMessage.collectAsState()
    val isBusy by appState.isBusy.collectAsState()

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(
            text = "Soma & Dual-Anchor Witness",
            style = MaterialTheme.typography.titleLarge,
            fontWeight = FontWeight.SemiBold,
        )

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Text("Device Chain", fontWeight = FontWeight.SemiBold)
                Text("Device ID: $deviceId", fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
                Text("Last signed seq: ${chainState.lastSeq}")
                Text("Pending offline queue: ${chainState.pending.size}")
                chainState.lastHash?.let { hash ->
                    Text(
                        text = "Tip hash: ${hash.take(24)}...",
                        fontFamily = FontFamily.Monospace,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Button(
                onClick = { appState.recordSomaObservation() },
                enabled = !isBusy,
                modifier = Modifier.weight(1f),
            ) {
                Text("Sign Window")
            }
            FilledTonalButton(
                onClick = { appState.syncSomaObservations() },
                enabled = !isBusy && chainState.pending.isNotEmpty(),
                modifier = Modifier.weight(1f),
            ) {
                Text("Sync (${chainState.pending.size})")
            }
        }

        sample?.let { snap ->
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text("Latest Local Sensor Snapshot", fontWeight = FontWeight.SemiBold)
                    Text("Phone: motion=${snap.phoneState.motion}, charging=${snap.phoneState.charging}, battery=${snap.phoneState.batteryPct?.toInt() ?: "?"}%")
                    Text("Coupling: ${snap.couplingState.mode.wireValue} (p=${snap.couplingState.pAttached})")
                    Text("Person: ${snap.personState.status.wireValue} (conf=${snap.personState.locationConfidence})")
                    Text(
                        text = "World: pressure=${snap.worldState.pressureHpa ?: "-"} hPa, " +
                            "temp=${snap.worldState.tempC ?: "-"} C, " +
                            "humidity=${snap.worldState.humidityPct ?: "-"}%",
                    )
                }
            }
        }

        somaLatest?.let { remote ->
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text("Server Witness Anchoring", fontWeight = FontWeight.SemiBold)
                    Text("Total observations: ${remote.totalObservations}")
                    Text("Witness-anchored: ${remote.anchoredObservations}")
                }
            }
        }

        statusMessage?.let { msg ->
            Text(msg, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
        }
        errorMessage?.let { err ->
            Text(err, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        }
    }
}
