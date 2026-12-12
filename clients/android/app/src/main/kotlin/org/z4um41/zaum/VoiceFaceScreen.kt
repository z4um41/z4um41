package org.z4um41.zaum

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.z4um41.zaum.core.VoiceConnectionState
import org.z4um41.zaum.core.VoiceTranscriptItem

@Composable
fun VoiceFaceScreen(appState: AppState) {
    val connectionState by appState.voiceClient.connectionState.collectAsState()
    val transcript by appState.voiceClient.transcript.collectAsState()
    var inputText by remember { mutableStateOf("") }

    val stateLabel = when (val state = connectionState) {
        is VoiceConnectionState.Disconnected -> "Disconnected"
        is VoiceConnectionState.Connecting -> "Connecting..."
        is VoiceConnectionState.Live -> "Live (${state.mode})"
        is VoiceConnectionState.Failed -> "Failed: ${state.reason}"
    }
    val isConnected = connectionState is VoiceConnectionState.Live ||
        connectionState is VoiceConnectionState.Connecting

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = "Voice Face",
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.SemiBold,
                )
                Text(
                    text = stateLabel,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (isConnected) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = { appState.interruptVoice() }) {
                        Text("Interrupt")
                    }
                    FilledTonalButton(onClick = { appState.disconnectVoice() }) {
                        Text("Hang Up")
                    }
                }
            } else {
                Button(onClick = { appState.connectVoice() }) {
                    Text("Connect")
                }
            }
        }

        LazyColumn(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(transcript, key = { it.id }) { item ->
                TranscriptBubble(item)
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            OutlinedTextField(
                value = inputText,
                onValueChange = { inputText = it },
                placeholder = { Text("Say or type a turn...") },
                singleLine = true,
                modifier = Modifier.weight(1f),
            )
            Spacer(modifier = Modifier.width(8.dp))
            Button(
                onClick = {
                    val toSend = inputText.trim()
                    if (toSend.isNotEmpty()) {
                        appState.voiceClient.sendText(toSend)
                        inputText = ""
                    }
                },
                enabled = connectionState is VoiceConnectionState.Live && inputText.isNotBlank(),
            ) {
                Text("Send")
            }
        }
    }
}

@Composable
private fun TranscriptBubble(item: VoiceTranscriptItem) {
    val containerColor = when (item.role) {
        VoiceTranscriptItem.Role.YOU -> MaterialTheme.colorScheme.primaryContainer
        VoiceTranscriptItem.Role.ZAUM -> MaterialTheme.colorScheme.secondaryContainer
        VoiceTranscriptItem.Role.SYSTEM -> MaterialTheme.colorScheme.surfaceVariant
    }
    val roleLabel = when (item.role) {
        VoiceTranscriptItem.Role.YOU -> "You"
        VoiceTranscriptItem.Role.ZAUM -> "ZAUM"
        VoiceTranscriptItem.Role.SYSTEM -> "System"
    }
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = containerColor),
    ) {
        Column(modifier = Modifier.padding(12.dp)) {
            Text(
                text = roleLabel,
                style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.Bold,
            )
            Text(
                text = item.text,
                style = MaterialTheme.typography.bodyMedium,
            )
            if (item.audioMime != null) {
                Text(
                    text = "Audio payload: ${item.audioMime} (${item.audioData?.size ?: 0} bytes)",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}
