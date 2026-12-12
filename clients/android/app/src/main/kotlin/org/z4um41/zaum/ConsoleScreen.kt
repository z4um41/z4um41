package org.z4um41.zaum

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.z4um41.zaum.core.ActionDecision
import org.z4um41.zaum.core.BeingNode
import org.z4um41.zaum.core.OutsideSleepState
import org.z4um41.zaum.core.PendingAction

@Composable
fun ConsoleScreen(appState: AppState) {
    val snapshot by appState.consoleSnapshot.collectAsState()
    val statusMessage by appState.statusMessage.collectAsState()
    val errorMessage by appState.errorMessage.collectAsState()
    val isBusy by appState.isBusy.collectAsState()

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = "Owner Console",
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.SemiBold,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilledTonalButton(
                        onClick = { appState.refreshConsole() },
                        enabled = !isBusy,
                    ) {
                        Text("Refresh")
                    }
                    OutlinedButton(onClick = { appState.unpair() }) {
                        Text("Unpair")
                    }
                }
            }
        }

        statusMessage?.let { msg ->
            item {
                Text(msg, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
            }
        }
        errorMessage?.let { err ->
            item {
                Text(err, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            }
        }

        val snap = snapshot
        if (snap == null) {
            item {
                Text(
                    text = "No console snapshot loaded yet.",
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        } else {
            item {
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        modifier = Modifier.padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Text("Spend & Witness", fontWeight = FontWeight.SemiBold)
                        Text("24h spend: ${'$'}${snap.spend.spend24hUsd} (projected monthly: ${'$'}${snap.spend.projectedMonthlyUsd})")
                        Text("Witness commits: ${snap.witness.commitCount} (${snap.witness.otsStatus})")
                        snap.witness.head?.let { head ->
                            Text(
                                text = "Head: ${head.take(24)}...",
                                fontFamily = FontFamily.Monospace,
                                style = MaterialTheme.typography.bodySmall,
                            )
                        }
                    }
                }
            }

            item {
                Text(
                    text = "Pending Approvals (${snap.pendingActions.size})",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                )
            }
            if (snap.pendingActions.isEmpty()) {
                item {
                    Text(
                        text = "No pending action requests.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            } else {
                items(snap.pendingActions, key = { it.requestId }) { action ->
                    PendingActionCard(action, isBusy, appState)
                }
            }

            item {
                HorizontalDivider()
                Text(
                    text = "Beings & Outside Sleep Switches (${snap.network.nodes.size})",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.padding(top = 8.dp),
                )
            }
            items(snap.network.nodes, key = { it.being }) { node ->
                BeingNodeCard(node, isBusy, appState)
            }
        }
    }
}

@Composable
private fun PendingActionCard(
    action: PendingAction,
    isBusy: Boolean,
    appState: AppState,
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text("${action.being} -> ${action.action}", fontWeight = FontWeight.SemiBold)
            Text(
                text = "Request: ${action.requestId}",
                style = MaterialTheme.typography.bodySmall,
                fontFamily = FontFamily.Monospace,
            )
            action.argumentsJson?.let { args ->
                Text(
                    text = args.toString(),
                    style = MaterialTheme.typography.bodySmall,
                    fontFamily = FontFamily.Monospace,
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(
                    onClick = { appState.decideAction(action.requestId, ActionDecision.ALLOW, false) },
                    enabled = !isBusy,
                ) {
                    Text("Approve")
                }
                FilledTonalButton(
                    onClick = { appState.decideAction(action.requestId, ActionDecision.ALLOW, true) },
                    enabled = !isBusy,
                ) {
                    Text("Standing")
                }
                OutlinedButton(
                    onClick = { appState.decideAction(action.requestId, ActionDecision.DENY, false) },
                    enabled = !isBusy,
                ) {
                    Text("Deny")
                }
            }
        }
    }
}

@Composable
private fun BeingNodeCard(
    node: BeingNode,
    isBusy: Boolean,
    appState: AppState,
) {
    val awake = node.state.equals("awake", ignoreCase = true)
    Card(modifier = Modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(14.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(node.being, fontWeight = FontWeight.SemiBold)
                Text(
                    text = "State: ${node.state} (${node.stateReason ?: "none"})",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Switch(
                checked = awake,
                enabled = !isBusy,
                onCheckedChange = { wantAwake ->
                    appState.setOutsideSleepState(
                        being = node.being,
                        state = if (wantAwake) OutsideSleepState.AWAKE else OutsideSleepState.ASLEEP,
                    )
                },
            )
        }
    }
}
