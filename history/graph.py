"""Per-searcher passive memory graph, novelty/familiarity scoring, and surprise gate.

Implements the passive-memory-graph specification:
- Exact edges from the record (reply_to, thread, same_sender, mention, cited_source)
  and embedding similarity edges (similar) computed once at chunk write time,
  updating both endpoints in the same write.
- Strict per-searcher isolation upholding memory-visibility: each searcher's
  shared graph contains only chunks that searcher can see, so invisible chunks
  never enter neighbor lists or alter distances, scores, clusters, bridges, or walks.
- Strict two-tier isolation: a being's own private graph (outside-ingested raw
  chunks and pair dialogue) is partitioned by being and readable only by that
  being's paired sides, with zero cross-edges to the shared graph.
- Deterministic code-only novelty and familiarity scoring, classification into
  reminds / news / redundant, bridge detection across unconnected clusters,
  incremental wake diffing, bounded-walk passive recall with explicit edge paths,
  and a percentile-based SurpriseGate with shadow-mode comparison.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, Union


EXACT_EDGE_KINDS = frozenset({
    'reply_to',
    'thread',
    'same_sender',
    'mention',
    'cited_source',
})
SIMILAR_EDGE_KIND = 'similar'
ALL_EDGE_KINDS = EXACT_EDGE_KINDS | {SIMILAR_EDGE_KIND}

DEFAULT_HOPS = 2
DEFAULT_EDGES_PER_CHUNK = 6
DEFAULT_DECAY = 0.5
DEFAULT_RECENCY_WINDOW = 5
DEFAULT_SIMILAR_K = 6
DEFAULT_SIMILAR_MAX_DISTANCE = 0.5
DEFAULT_NOVELTY_THRESHOLD = 0.25
DEFAULT_FAMILIARITY_THRESHOLD = 0.5


def cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute deterministic cosine distance in [0.0, 2.0] between two vectors."""
    if not a or len(a) != len(b):
        raise ValueError('embeddings must be non-empty sequences of equal length')
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b):
        fx = float(x)
        fy = float(y)
        dot += fx * fy
        norm_a += fx * fx
        norm_b += fy * fy
    if norm_a == 0.0 or norm_b == 0.0:
        return 1.0
    cos_sim = dot / (math.sqrt(norm_a) * math.sqrt(norm_b))
    if cos_sim > 1.0:
        cos_sim = 1.0
    elif cos_sim < -1.0:
        cos_sim = -1.0
    dist = 1.0 - cos_sim
    if abs(dist) < 1e-12:
        return 0.0
    return dist


def _percentile(values: Sequence[float], pct: float) -> float:
    """Deterministic linear-interpolation percentile over non-empty values."""
    if not values:
        raise ValueError('cannot compute percentile of empty sequence')
    if not 0.0 <= pct <= 100.0:
        raise ValueError('percentile must be between 0 and 100')
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = int(math.floor(rank))
    high = int(math.ceil(rank))
    if low == high:
        return ordered[low]
    weight = rank - low
    return ordered[low] * (1.0 - weight) + ordered[high] * weight


@dataclass(frozen=True)
class Chunk:
    """An indexed memory chunk with provenance and optional embedding."""
    chunk_id: str
    text: str = ''
    embedding: Optional[tuple[float, ...]] = None
    room_id: Optional[str] = None
    event_id: Optional[str] = None
    sender: Optional[str] = None
    thread: Optional[str] = None
    reply_to: Optional[str] = None
    mentions: tuple[str, ...] = ()
    cited_sources: tuple[str, ...] = ()
    tier: str = 'shared'
    owner_being: Optional[str] = None
    source: str = 'room'
    sent_at: Optional[str] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.chunk_id, str) or not self.chunk_id:
            raise ValueError('chunk_id must be a non-empty string')
        if self.tier not in ('shared', 'private'):
            raise ValueError("tier must be 'shared' or 'private'")
        if self.tier == 'private':
            if not isinstance(self.owner_being, str) or not self.owner_being:
                raise ValueError('private chunks require a non-empty owner_being')
        else:
            if self.owner_being is not None:
                raise ValueError('shared chunks must not set owner_being')
        if self.embedding is not None:
            object.__setattr__(self, 'embedding', tuple(float(x) for x in self.embedding))
            if not self.embedding:
                raise ValueError('embedding must be non-empty when supplied')
        object.__setattr__(self, 'mentions', tuple(self.mentions))
        object.__setattr__(self, 'cited_sources', tuple(self.cited_sources))
        object.__setattr__(self, 'metadata', dict(self.metadata))

    def to_dict(self) -> dict[str, Any]:
        return {
            'chunk_id': self.chunk_id,
            'event_id': self.event_id,
            'room_id': self.room_id,
            'sender': self.sender,
            'thread': self.thread,
            'reply_to': self.reply_to,
            'text': self.text,
            'tier': self.tier,
            'owner_being': self.owner_being,
            'source': self.source,
            'sent_at': self.sent_at,
        }


@dataclass(frozen=True)
class GraphEdge:
    """A typed edge between two visible chunks."""
    source: str
    target: str
    kind: str
    distance: float = 0.0

    def __post_init__(self) -> None:
        if self.kind not in ALL_EDGE_KINDS:
            raise ValueError(f'unknown edge kind: {self.kind}')
        if self.distance < 0.0:
            raise ValueError('edge distance must be non-negative')

    def to_dict(self) -> dict[str, Any]:
        return {
            'source': self.source,
            'target': self.target,
            'kind': self.kind,
            'distance': round(self.distance, 6),
        }


@dataclass(frozen=True)
class BridgeReport:
    """Report of a chunk joining two or more previously unconnected clusters."""
    chunk_id: str
    clusters: tuple[str, ...]
    neighbors_by_cluster: Mapping[str, tuple[str, ...]]

    def to_dict(self) -> dict[str, Any]:
        return {
            'chunk_id': self.chunk_id,
            'clusters': list(self.clusters),
            'neighbors_by_cluster': {k: list(v) for k, v in self.neighbors_by_cluster.items()},
        }


@dataclass(frozen=True)
class ChunkScore:
    """Deterministic code-only novelty, familiarity, and surprise scores."""
    chunk_id: str
    novelty: float
    familiarity: float
    classification: str
    surprise: float
    is_bridge: bool = False
    bridge: Optional[BridgeReport] = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            'chunk_id': self.chunk_id,
            'novelty': round(self.novelty, 6),
            'familiarity': round(self.familiarity, 6),
            'classification': self.classification,
            'surprise': round(self.surprise, 6),
            'is_bridge': self.is_bridge,
        }
        if self.bridge is not None:
            data['bridge'] = self.bridge.to_dict()
        return data


@dataclass(frozen=True)
class WalkHit:
    """A single recalled chunk reached during a bounded passive-recall walk."""
    chunk_id: str
    score: float
    hop: int
    path: tuple[GraphEdge, ...]
    path_tokens: tuple[str, ...]
    chunk: Chunk

    def to_dict(self) -> dict[str, Any]:
        return {
            'chunk_id': self.chunk_id,
            'event_id': self.chunk.event_id,
            'room_id': self.chunk.room_id,
            'sender': self.chunk.sender,
            'text': self.chunk.text,
            'sent_at': self.chunk.sent_at,
            'score': round(self.score, 6),
            'hop': self.hop,
            'path': [edge.to_dict() for edge in self.path],
            'path_tokens': list(self.path_tokens),
        }


@dataclass(frozen=True)
class WalkResult:
    """Result of a bounded-walk passive recall."""
    starting_chunks: tuple[str, ...]
    results: tuple[WalkHit, ...]
    settings: Mapping[str, Any]
    stopped_by: str
    limit_reached: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            'starting_chunks': list(self.starting_chunks),
            'results': [hit.to_dict() for hit in self.results],
            'settings': dict(self.settings),
            'stopped_by': self.stopped_by,
            'limit_reached': self.limit_reached,
        }


@dataclass(frozen=True)
class WakeResult:
    """Result of an incremental wake over a searcher's graph."""
    searcher_id: str
    tier: str
    new_event_ids: tuple[str, ...]
    unchanged_event_ids: tuple[str, ...]
    scored_count: int
    scores: Mapping[str, ChunkScore]
    classifications: Mapping[str, tuple[str, ...]]
    bridges: tuple[BridgeReport, ...]
    walk: WalkResult
    settings: Mapping[str, Any]
    kind: str = 'recalled_history_not_new_observation'

    def to_dict(self) -> dict[str, Any]:
        return {
            'kind': self.kind,
            'searcher_id': self.searcher_id,
            'tier': self.tier,
            'new_event_ids': list(self.new_event_ids),
            'unchanged_event_ids': list(self.unchanged_event_ids),
            'scored_count': self.scored_count,
            'scores': {k: v.to_dict() for k, v in self.scores.items()},
            'classifications': {k: list(v) for k, v in self.classifications.items()},
            'bridges': [b.to_dict() for b in self.bridges],
            'walk': self.walk.to_dict(),
            'settings': dict(self.settings),
        }


@dataclass(frozen=True)
class _SearcherProfile:
    searcher_id: str
    visible_rooms: frozenset[str]
    being: Optional[str] = None
    can_read_private: bool = False


class _GraphPartition:
    """Isolated graph partition (either one searcher's shared view or one being's private graph)."""

    def __init__(
        self,
        *,
        similar_k: int = DEFAULT_SIMILAR_K,
        similar_max_distance: Optional[float] = DEFAULT_SIMILAR_MAX_DISTANCE,
    ) -> None:
        self.similar_k = similar_k
        self.similar_max_distance = similar_max_distance
        self.chunks: dict[str, Chunk] = {}
        self.by_event_id: dict[str, str] = {}
        self.adjacency: dict[str, dict[tuple[str, str], GraphEdge]] = {}
        self.bridges: dict[str, BridgeReport] = {}

    def _add_edge(self, source: str, target: str, kind: str, distance: float = 0.0) -> None:
        if source == target:
            return
        self.adjacency.setdefault(source, {})[(target, kind)] = GraphEdge(
            source=source, target=target, kind=kind, distance=distance
        )

    def _add_undirected_edge(self, a: str, b: str, kind: str, distance: float = 0.0) -> None:
        self._add_edge(a, b, kind, distance)
        self._add_edge(b, a, kind, distance)

    def resolve_id(self, identifier: str) -> Optional[str]:
        if identifier in self.chunks:
            return identifier
        return self.by_event_id.get(identifier)

    def _connect_exact_edges(
        self,
        chunk: Chunk,
        explicit_edges: Sequence[tuple[str, str]] = (),
    ) -> None:
        cid = chunk.chunk_id
        # Explicit exact edges
        for target_ref, kind in explicit_edges:
            if kind not in EXACT_EDGE_KINDS:
                raise ValueError(f'explicit edge kind must be exact, got: {kind}')
            target_id = self.resolve_id(target_ref)
            if target_id is not None and target_id != cid:
                self._add_undirected_edge(cid, target_id, kind, 0.0)

        # reply_to
        if chunk.reply_to:
            target_id = self.resolve_id(chunk.reply_to)
            if target_id is not None and target_id != cid:
                self._add_undirected_edge(cid, target_id, 'reply_to', 0.0)

        chunk_cited = set(chunk.cited_sources)
        chunk_mentions = set(chunk.mentions)

        for other_id, other in self.chunks.items():
            if other_id == cid:
                continue
            # Reverse reply_to (in case an earlier chunk referenced this event/chunk id)
            if other.reply_to and other.reply_to in (cid, chunk.event_id):
                self._add_undirected_edge(cid, other_id, 'reply_to', 0.0)

            # thread
            if chunk.thread and (
                (other.thread == chunk.thread and other.room_id == chunk.room_id)
                or (other.event_id == chunk.thread and other.room_id == chunk.room_id)
            ):
                self._add_undirected_edge(cid, other_id, 'thread', 0.0)
            elif other.thread and chunk.event_id == other.thread and other.room_id == chunk.room_id:
                self._add_undirected_edge(cid, other_id, 'thread', 0.0)

            # same_sender
            if chunk.sender and other.sender == chunk.sender:
                self._add_undirected_edge(cid, other_id, 'same_sender', 0.0)

            # mention
            if chunk_mentions and (
                (other.sender and other.sender in chunk_mentions)
                or other_id in chunk_mentions
                or (other.event_id and other.event_id in chunk_mentions)
            ):
                self._add_undirected_edge(cid, other_id, 'mention', 0.0)
            elif other.mentions and (
                (chunk.sender and chunk.sender in other.mentions)
                or cid in other.mentions
                or (chunk.event_id and chunk.event_id in other.mentions)
            ):
                self._add_undirected_edge(cid, other_id, 'mention', 0.0)

            # cited_source
            if chunk_cited and other.cited_sources and (chunk_cited & set(other.cited_sources)):
                self._add_undirected_edge(cid, other_id, 'cited_source', 0.0)

    def _connect_similar_edges(self, chunk: Chunk) -> None:
        if chunk.embedding is None or self.similar_k <= 0:
            return
        cid = chunk.chunk_id
        candidates: list[tuple[float, str]] = []
        for other_id, other in self.chunks.items():
            if other_id == cid or other.embedding is None:
                continue
            dist = cosine_distance(chunk.embedding, other.embedding)
            if self.similar_max_distance is not None and dist > self.similar_max_distance:
                continue
            candidates.append((dist, other_id))
        candidates.sort(key=lambda item: (item[0], item[1]))
        for dist, other_id in candidates[: self.similar_k]:
            # Update both endpoints in the same write so older chunks stay current.
            self._add_undirected_edge(cid, other_id, SIMILAR_EDGE_KIND, dist)

    def add_chunk(
        self,
        chunk: Chunk,
        *,
        explicit_edges: Sequence[tuple[str, str]] = (),
    ) -> Optional[BridgeReport]:
        # Snapshot clusters BEFORE inserting this chunk so we detect bridges accurately.
        prior_clusters = self.clusters()
        self.chunks[chunk.chunk_id] = chunk
        if chunk.event_id:
            self.by_event_id[chunk.event_id] = chunk.chunk_id
        self.adjacency.setdefault(chunk.chunk_id, {})

        self._connect_exact_edges(chunk, explicit_edges=explicit_edges)
        self._connect_similar_edges(chunk)

        # Check whether the new chunk's neighbors fall in 2+ previously unconnected clusters.
        bridge = self._bridge_from_cluster_map(chunk.chunk_id, prior_clusters)
        if bridge is not None:
            self.bridges[chunk.chunk_id] = bridge
        return bridge

    def rebuild_similar_edges(self, embeddings_by_chunk: Mapping[str, Sequence[float]]) -> int:
        """Drop all derived similar edges, update embeddings, and recompute similar edges."""
        # Update chunk embeddings for chunks in this partition.
        for cid, chunk in list(self.chunks.items()):
            if cid in embeddings_by_chunk:
                new_emb = tuple(float(x) for x in embeddings_by_chunk[cid])
                self.chunks[cid] = Chunk(
                    chunk_id=chunk.chunk_id,
                    text=chunk.text,
                    embedding=new_emb,
                    room_id=chunk.room_id,
                    event_id=chunk.event_id,
                    sender=chunk.sender,
                    thread=chunk.thread,
                    reply_to=chunk.reply_to,
                    mentions=chunk.mentions,
                    cited_sources=chunk.cited_sources,
                    tier=chunk.tier,
                    owner_being=chunk.owner_being,
                    source=chunk.source,
                    sent_at=chunk.sent_at,
                    metadata=chunk.metadata,
                )
        # Remove all similar edges while preserving exact edges.
        for cid in self.adjacency:
            self.adjacency[cid] = {
                key: edge
                for key, edge in self.adjacency[cid].items()
                if edge.kind != SIMILAR_EDGE_KIND
            }
        # Recompute similar edges deterministically across all chunks in this partition.
        similar_count = 0
        ordered_ids = sorted(self.chunks)
        for cid in ordered_ids:
            self._connect_similar_edges(self.chunks[cid])
        for edges in self.adjacency.values():
            similar_count += sum(1 for e in edges.values() if e.kind == SIMILAR_EDGE_KIND)
        return similar_count // 2

    def neighbors(
        self,
        chunk_id: str,
        *,
        kinds: Optional[Iterable[str]] = None,
    ) -> list[GraphEdge]:
        resolved = self.resolve_id(chunk_id)
        if resolved is None:
            return []
        allowed = set(kinds) if kinds is not None else None
        edges = [
            edge
            for edge in self.adjacency.get(resolved, {}).values()
            if allowed is None or edge.kind in allowed
        ]
        edges.sort(key=lambda e: (e.distance, e.kind, e.target))
        return edges

    def clusters(self, *, exclude: Iterable[str] = ()) -> dict[str, str]:
        """Compute deterministic connected-component cluster IDs for visible nodes."""
        excluded = set(exclude)
        visited: set[str] = set()
        cluster_of: dict[str, str] = {}
        for cid in sorted(self.chunks):
            if cid in excluded or cid in visited:
                continue
            component: list[str] = []
            queue: deque[str] = deque([cid])
            visited.add(cid)
            while queue:
                current = queue.popleft()
                component.append(current)
                for edge in self.adjacency.get(current, {}).values():
                    nxt = edge.target
                    if nxt in excluded or nxt in visited:
                        continue
                    visited.add(nxt)
                    queue.append(nxt)
            cluster_id = f'cluster:{min(component)}'
            for member in component:
                cluster_of[member] = cluster_id
        return cluster_of

    def _bridge_from_cluster_map(
        self,
        chunk_id: str,
        cluster_of: Mapping[str, str],
    ) -> Optional[BridgeReport]:
        by_cluster: dict[str, list[str]] = {}
        for edge in self.adjacency.get(chunk_id, {}).values():
            target = edge.target
            cluster_id = cluster_of.get(target)
            if cluster_id is None:
                continue
            members = by_cluster.setdefault(cluster_id, [])
            if target not in members:
                members.append(target)
        if len(by_cluster) < 2:
            return None
        ordered_clusters = tuple(sorted(by_cluster))
        return BridgeReport(
            chunk_id=chunk_id,
            clusters=ordered_clusters,
            neighbors_by_cluster={
                cid: tuple(sorted(by_cluster[cid])) for cid in ordered_clusters
            },
        )

    def detect_bridge(self, chunk_id: str) -> Optional[BridgeReport]:
        resolved = self.resolve_id(chunk_id)
        if resolved is None:
            return None
        if resolved in self.bridges:
            return self.bridges[resolved]
        cluster_of = self.clusters(exclude={resolved})
        return self._bridge_from_cluster_map(resolved, cluster_of)

    def walk(
        self,
        start_ids: Sequence[str],
        *,
        hops: int = DEFAULT_HOPS,
        edges_per_chunk: int = DEFAULT_EDGES_PER_CHUNK,
        decay: float = DEFAULT_DECAY,
        edge_kinds: Optional[Iterable[str]] = None,
    ) -> WalkResult:
        if type(hops) is not int or hops < 0:
            raise ValueError('hops must be a non-negative integer')
        if type(edges_per_chunk) is not int or edges_per_chunk < 1:
            raise ValueError('edges_per_chunk must be a positive integer')
        if not 0.0 < decay <= 1.0:
            raise ValueError('decay must be in (0.0, 1.0]')

        resolved_starts: list[str] = []
        for sid in start_ids:
            resolved = self.resolve_id(sid)
            if resolved is not None and resolved not in resolved_starts:
                resolved_starts.append(resolved)

        start_set = set(resolved_starts)
        # best_hits maps target_chunk_id -> (score, hop, path, path_tokens)
        best_hits: dict[str, tuple[float, int, tuple[GraphEdge, ...], tuple[str, ...]]] = {}
        limit_reached = False
        stopped_by = 'exhausted'

        for start in resolved_starts:
            # Frontier items: (node_id, weight, path_edges, path_tokens, visited_in_path)
            frontier: list[tuple[str, float, tuple[GraphEdge, ...], tuple[str, ...], frozenset[str]]] = [
                (start, 1.0, (), (start,), frozenset({start}))
            ]
            for hop in range(1, hops + 1):
                next_frontier: list[
                    tuple[str, float, tuple[GraphEdge, ...], tuple[str, ...], frozenset[str]]
                ] = []
                for node_id, weight, path_edges, path_tokens, visited in frontier:
                    edges = self.neighbors(node_id, kinds=edge_kinds)[:edges_per_chunk]
                    for edge in edges:
                        target = edge.target
                        if target in visited:
                            continue
                        affinity = 1.0 if edge.kind in EXACT_EDGE_KINDS else max(0.0, 1.0 - edge.distance)
                        if affinity <= 0.0:
                            continue
                        next_weight = weight * decay * affinity
                        next_path = path_edges + (edge,)
                        next_tokens = path_tokens + (edge.kind, target)
                        next_visited = visited | {target}
                        if target not in start_set:
                            prev = best_hits.get(target)
                            if prev is None or (next_weight, -hop) > (prev[0], -prev[1]):
                                best_hits[target] = (next_weight, hop, next_path, next_tokens)
                        next_frontier.append((target, next_weight, next_path, next_tokens, next_visited))
                frontier = next_frontier
                if not frontier:
                    break

            # Check if the frontier at the hop limit still has unvisited outgoing edges.
            if frontier:
                for node_id, _weight, _path_edges, _path_tokens, visited in frontier:
                    edges = self.neighbors(node_id, kinds=edge_kinds)[:edges_per_chunk]
                    if any(edge.target not in visited for edge in edges):
                        limit_reached = True
                        stopped_by = f'hop_limit:{hops}'
                        break

        hits = [
            WalkHit(
                chunk_id=cid,
                score=score,
                hop=hop,
                path=path_edges,
                path_tokens=path_tokens,
                chunk=self.chunks[cid],
            )
            for cid, (score, hop, path_edges, path_tokens) in best_hits.items()
        ]
        hits.sort(key=lambda h: (-h.score, h.hop, h.chunk_id))
        return WalkResult(
            starting_chunks=tuple(resolved_starts),
            results=tuple(hits),
            settings={'hops': hops, 'edges_per_chunk': edges_per_chunk, 'decay': decay},
            stopped_by=stopped_by,
            limit_reached=limit_reached,
        )


class PassiveMemoryGraph:
    """Per-searcher passive memory graph with two-tier shared/private isolation."""

    def __init__(
        self,
        *,
        embedding_model: str = 'default',
        similar_k: int = DEFAULT_SIMILAR_K,
        similar_max_distance: Optional[float] = DEFAULT_SIMILAR_MAX_DISTANCE,
        recency_window: int = DEFAULT_RECENCY_WINDOW,
        novelty_threshold: float = DEFAULT_NOVELTY_THRESHOLD,
        familiarity_threshold: float = DEFAULT_FAMILIARITY_THRESHOLD,
    ) -> None:
        if type(recency_window) is not int or recency_window < 1:
            raise ValueError('recency_window must be a positive integer')
        self.embedding_model = embedding_model
        self.similar_k = similar_k
        self.similar_max_distance = similar_max_distance
        self.recency_window = recency_window
        self.novelty_threshold = novelty_threshold
        self.familiarity_threshold = familiarity_threshold

        self._searchers: dict[str, _SearcherProfile] = {}
        self._shared_chunks: dict[str, Chunk] = {}
        self._shared_explicit_edges: dict[str, tuple[tuple[str, str], ...]] = {}
        self._shared_graphs: dict[str, _GraphPartition] = {}
        self._private_graphs: dict[str, _GraphPartition] = {}

        # Context history keyed by (searcher_id, tier, owner_being)
        self._loaded_contexts: dict[tuple[str, str, Optional[str]], list[tuple[str, ...]]] = {}
        # Cached scores keyed by (searcher_id, tier, owner_being, context_version, chunk_id)
        self._score_cache: dict[tuple[str, str, Optional[str], int, str], ChunkScore] = {}
        self._context_version: dict[tuple[str, str, Optional[str]], int] = {}

    def register_searcher(
        self,
        searcher_id: str,
        *,
        visible_rooms: Iterable[str] = (),
        being: Optional[str] = None,
        can_read_private: bool = False,
    ) -> None:
        """Register or update a searcher's visibility scope and being membership."""
        if not isinstance(searcher_id, str) or not searcher_id:
            raise ValueError('searcher_id must be a non-empty string')
        profile = _SearcherProfile(
            searcher_id=searcher_id,
            visible_rooms=frozenset(visible_rooms),
            being=being,
            can_read_private=bool(can_read_private),
        )
        self._searchers[searcher_id] = profile
        # Build this searcher's isolated shared partition from currently visible shared chunks only.
        partition = _GraphPartition(
            similar_k=self.similar_k,
            similar_max_distance=self.similar_max_distance,
        )
        for cid, chunk in self._shared_chunks.items():
            if chunk.room_id in profile.visible_rooms:
                partition.add_chunk(
                    chunk,
                    explicit_edges=self._shared_explicit_edges.get(cid, ()),
                )
        self._shared_graphs[searcher_id] = partition
        self._bump_context_version(searcher_id, 'shared', None)

    def _bump_context_version(
        self,
        searcher_id: str,
        tier: str,
        owner_being: Optional[str],
    ) -> None:
        key = (searcher_id, tier, owner_being)
        self._context_version[key] = self._context_version.get(key, 0) + 1

    def _get_partition(
        self,
        searcher_id: str,
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
    ) -> _GraphPartition:
        if searcher_id not in self._searchers:
            raise PermissionError(f'unregistered searcher: {searcher_id}')
        profile = self._searchers[searcher_id]
        if tier == 'shared':
            return self._shared_graphs[searcher_id]
        if tier == 'private':
            target_being = owner_being if owner_being is not None else profile.being
            if not profile.can_read_private or not target_being or profile.being != target_being:
                raise PermissionError(
                    f'searcher {searcher_id} is not authorized to read private graph for {target_being}'
                )
            return self._private_graphs.setdefault(
                target_being,
                _GraphPartition(
                    similar_k=self.similar_k,
                    similar_max_distance=self.similar_max_distance,
                ),
            )
        raise ValueError("tier must be 'shared' or 'private'")

    def add_chunk(
        self,
        chunk: Chunk,
        *,
        explicit_edges: Sequence[tuple[str, str]] = (),
    ) -> dict[str, Optional[BridgeReport]]:
        """Index a chunk once, computing exact and similar edges per visible partition."""
        if chunk.tier == 'private':
            assert chunk.owner_being is not None
            partition = self._private_graphs.setdefault(
                chunk.owner_being,
                _GraphPartition(
                    similar_k=self.similar_k,
                    similar_max_distance=self.similar_max_distance,
                ),
            )
            bridge = partition.add_chunk(chunk, explicit_edges=explicit_edges)
            return {f'private:{chunk.owner_being}': bridge}

        self._shared_chunks[chunk.chunk_id] = chunk
        self._shared_explicit_edges[chunk.chunk_id] = tuple(explicit_edges)
        bridges: dict[str, Optional[BridgeReport]] = {}
        for searcher_id, profile in self._searchers.items():
            if chunk.room_id in profile.visible_rooms:
                bridge = self._shared_graphs[searcher_id].add_chunk(
                    chunk, explicit_edges=explicit_edges
                )
                bridges[searcher_id] = bridge
        return bridges

    def rebuild_similar_edges(
        self,
        new_embedding_model: str,
        embeddings_by_chunk: Mapping[str, Sequence[float]],
    ) -> dict[str, Any]:
        """Rebuild all derived similar edges when the embedding model changes."""
        if not isinstance(new_embedding_model, str) or not new_embedding_model:
            raise ValueError('new_embedding_model must be a non-empty string')
        self.embedding_model = new_embedding_model
        for cid, chunk in list(self._shared_chunks.items()):
            if cid in embeddings_by_chunk:
                self._shared_chunks[cid] = Chunk(
                    chunk_id=chunk.chunk_id,
                    text=chunk.text,
                    embedding=tuple(float(x) for x in embeddings_by_chunk[cid]),
                    room_id=chunk.room_id,
                    event_id=chunk.event_id,
                    sender=chunk.sender,
                    thread=chunk.thread,
                    reply_to=chunk.reply_to,
                    mentions=chunk.mentions,
                    cited_sources=chunk.cited_sources,
                    tier=chunk.tier,
                    owner_being=chunk.owner_being,
                    source=chunk.source,
                    sent_at=chunk.sent_at,
                    metadata=chunk.metadata,
                )
        shared_counts: dict[str, int] = {}
        for searcher_id, partition in self._shared_graphs.items():
            shared_counts[searcher_id] = partition.rebuild_similar_edges(embeddings_by_chunk)
            self._bump_context_version(searcher_id, 'shared', None)
        private_counts: dict[str, int] = {}
        for being, partition in self._private_graphs.items():
            private_counts[being] = partition.rebuild_similar_edges(embeddings_by_chunk)
        return {
            'embedding_model': self.embedding_model,
            'shared_similar_edges': shared_counts,
            'private_similar_edges': private_counts,
        }

    def visible_chunk_ids(
        self,
        searcher_id: str,
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
    ) -> list[str]:
        partition = self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        return sorted(partition.chunks)

    def neighbors(
        self,
        searcher_id: str,
        chunk_id: str,
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
        kinds: Optional[Iterable[str]] = None,
    ) -> list[GraphEdge]:
        partition = self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        return partition.neighbors(chunk_id, kinds=kinds)

    def clusters(
        self,
        searcher_id: str,
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
    ) -> dict[str, str]:
        partition = self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        return partition.clusters()

    def detect_bridge(
        self,
        searcher_id: str,
        chunk_id: str,
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
    ) -> Optional[BridgeReport]:
        partition = self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        return partition.detect_bridge(chunk_id)

    def record_loaded_context(
        self,
        searcher_id: str,
        event_ids: Sequence[str],
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
    ) -> None:
        """Record the event/chunk IDs present in a searcher's loaded context."""
        # Verify authorization first.
        partition = self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        resolved_being = owner_being if tier == 'private' else None
        if tier == 'private' and resolved_being is None:
            resolved_being = self._searchers[searcher_id].being
        key = (searcher_id, tier, resolved_being)
        # Only record identifiers visible in this partition (or raw IDs if not yet indexed).
        visible_ids = tuple(
            partition.resolve_id(eid) or eid for eid in event_ids
        )
        self._loaded_contexts.setdefault(key, []).append(visible_ids)
        self._bump_context_version(searcher_id, tier, resolved_being)

    def recent_context_ids(
        self,
        searcher_id: str,
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
    ) -> list[str]:
        self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        resolved_being = owner_being if tier == 'private' else None
        if tier == 'private' and resolved_being is None:
            resolved_being = self._searchers[searcher_id].being
        key = (searcher_id, tier, resolved_being)
        contexts = self._loaded_contexts.get(key, [])[-self.recency_window :]
        seen: set[str] = set()
        ordered: list[str] = []
        for ctx in contexts:
            for cid in ctx:
                if cid not in seen:
                    seen.add(cid)
                    ordered.append(cid)
        return ordered

    def diff_context_events(
        self,
        searcher_id: str,
        new_event_ids: Sequence[str],
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
    ) -> tuple[list[str], list[str]]:
        """Compare new context event IDs against the previous loaded context."""
        partition = self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        resolved_being = owner_being if tier == 'private' else None
        if tier == 'private' and resolved_being is None:
            resolved_being = self._searchers[searcher_id].being
        key = (searcher_id, tier, resolved_being)
        history = self._loaded_contexts.get(key, [])
        previous = set(history[-1]) if history else set()
        added: list[str] = []
        unchanged: list[str] = []
        for eid in new_event_ids:
            resolved = partition.resolve_id(eid) or eid
            if resolved in previous:
                unchanged.append(resolved)
            else:
                added.append(resolved)
        return added, unchanged

    def score_chunk(
        self,
        searcher_id: str,
        chunk_ref: Union[str, Chunk],
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
        exclude_memory_ids: Iterable[str] = (),
        use_cache: bool = True,
    ) -> ChunkScore:
        """Compute deterministic novelty, familiarity, classification, and surprise."""
        partition = self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        resolved_being = owner_being if tier == 'private' else None
        if tier == 'private' and resolved_being is None:
            resolved_being = self._searchers[searcher_id].being
        ctx_key = (searcher_id, tier, resolved_being)
        ctx_ver = self._context_version.get(ctx_key, 0)

        if isinstance(chunk_ref, Chunk):
            chunk = chunk_ref
            cid = chunk.chunk_id
        else:
            resolved = partition.resolve_id(chunk_ref)
            if resolved is None:
                raise KeyError(f'chunk {chunk_ref!r} is not visible to searcher {searcher_id!r}')
            cid = resolved
            chunk = partition.chunks[cid]

        exclude_set = set(exclude_memory_ids)
        cache_key = (searcher_id, tier, resolved_being, ctx_ver, cid)
        if use_cache and not exclude_set and cache_key in self._score_cache:
            return self._score_cache[cache_key]

        # 1. Novelty: distance from last N=recency_window loaded contexts for this searcher.
        recent_ids = self.recent_context_ids(searcher_id, tier=tier, owner_being=resolved_being)
        if cid in recent_ids:
            novelty = 0.0
        else:
            recent_chunks = [partition.chunks[rid] for rid in recent_ids if rid in partition.chunks]
            if chunk.embedding is not None:
                recent_with_emb = [rc for rc in recent_chunks if rc.embedding is not None]
                if not recent_with_emb:
                    novelty = 1.0
                else:
                    min_recent = min(
                        cosine_distance(chunk.embedding, rc.embedding)
                        for rc in recent_with_emb
                        if rc.embedding is not None
                    )
                    novelty = min(1.0, max(0.0, min_recent))
            else:
                if any(rc.text and rc.text == chunk.text for rc in recent_chunks):
                    novelty = 0.0
                else:
                    novelty = 1.0

        # 2. Familiarity: closeness to anything in this searcher's visible memory (excluding self).
        excluded_for_mem = exclude_set | {cid}
        if chunk.embedding is not None:
            mem_chunks = [
                other
                for other_id, other in partition.chunks.items()
                if other_id not in excluded_for_mem and other.embedding is not None
            ]
            if not mem_chunks:
                familiarity = 0.0
            else:
                min_mem = min(
                    cosine_distance(chunk.embedding, other.embedding)
                    for other in mem_chunks
                    if other.embedding is not None
                )
                familiarity = max(0.0, min(1.0, 1.0 - min_mem))
        else:
            familiarity = 0.0

        # 3. Classification: reminds (novel + familiar), news (novel + unfamiliar), redundant (not novel).
        if novelty < self.novelty_threshold:
            classification = 'redundant'
        elif familiarity >= self.familiarity_threshold:
            classification = 'reminds'
        else:
            classification = 'news'

        # 4. Bridge check & deterministic surprise score.
        bridge = partition.detect_bridge(cid) if cid in partition.chunks else None
        is_bridge = bridge is not None
        if classification == 'redundant':
            surprise = 0.0
        else:
            surprise = novelty * (1.0 - 0.3 * familiarity)
        if is_bridge:
            surprise = max(surprise, 1.0)

        result = ChunkScore(
            chunk_id=cid,
            novelty=novelty,
            familiarity=familiarity,
            classification=classification,
            surprise=surprise,
            is_bridge=is_bridge,
            bridge=bridge,
        )
        if use_cache and not exclude_set:
            self._score_cache[cache_key] = result
        return result

    def walk(
        self,
        searcher_id: str,
        start_ids: Sequence[str],
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
        hops: int = DEFAULT_HOPS,
        edges_per_chunk: int = DEFAULT_EDGES_PER_CHUNK,
        decay: float = DEFAULT_DECAY,
        edge_kinds: Optional[Iterable[str]] = None,
    ) -> WalkResult:
        """Run a bounded-walk passive recall over a searcher's visible graph."""
        partition = self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        return partition.walk(
            start_ids,
            hops=hops,
            edges_per_chunk=edges_per_chunk,
            decay=decay,
            edge_kinds=edge_kinds,
        )

    def wake(
        self,
        searcher_id: str,
        context_event_ids: Sequence[str],
        *,
        tier: str = 'shared',
        owner_being: Optional[str] = None,
        hops: int = DEFAULT_HOPS,
        edges_per_chunk: int = DEFAULT_EDGES_PER_CHUNK,
        decay: float = DEFAULT_DECAY,
        edge_kinds: Optional[Iterable[str]] = None,
        record_context: bool = True,
    ) -> WakeResult:
        """Incremental wake: score only events new since the last loaded context and walk reminds."""
        partition = self._get_partition(searcher_id, tier=tier, owner_being=owner_being)
        added, unchanged = self.diff_context_events(
            searcher_id, context_event_ids, tier=tier, owner_being=owner_being
        )
        scores: dict[str, ChunkScore] = {}
        reminds: list[str] = []
        news: list[str] = []
        redundant: list[str] = []
        bridges: list[BridgeReport] = []

        # Score only newly added events that are visible in this partition.
        added_visible = [eid for eid in added if partition.resolve_id(eid) is not None]
        for cid in added_visible:
            chunk_score = self.score_chunk(
                searcher_id,
                cid,
                tier=tier,
                owner_being=owner_being,
            )
            scores[cid] = chunk_score
            if chunk_score.classification == 'reminds':
                reminds.append(cid)
            elif chunk_score.classification == 'news':
                news.append(cid)
            else:
                redundant.append(cid)
            if chunk_score.bridge is not None:
                bridges.append(chunk_score.bridge)

        # Sort reminds by highest surprise/familiarity deterministically.
        reminds.sort(key=lambda cid: (-scores[cid].familiarity, -scores[cid].novelty, cid))

        walk_result = partition.walk(
            reminds,
            hops=hops,
            edges_per_chunk=edges_per_chunk,
            decay=decay,
            edge_kinds=edge_kinds,
        )

        if record_context:
            self.record_loaded_context(
                searcher_id,
                context_event_ids,
                tier=tier,
                owner_being=owner_being,
            )

        settings = {
            'hops': hops,
            'edges_per_chunk': edges_per_chunk,
            'decay': decay,
            'recency_window': self.recency_window,
            'novelty_threshold': self.novelty_threshold,
            'familiarity_threshold': self.familiarity_threshold,
        }
        return WakeResult(
            searcher_id=searcher_id,
            tier=tier,
            new_event_ids=tuple(added_visible),
            unchanged_event_ids=tuple(unchanged),
            scored_count=len(scores),
            scores=scores,
            classifications={
                'reminds': tuple(reminds),
                'news': tuple(news),
                'redundant': tuple(redundant),
            },
            bridges=tuple(bridges),
            walk=walk_result,
            settings=settings,
        )


@dataclass(frozen=True)
class GateDecision:
    """Recorded decision from SurpriseGate, including shadow comparison data."""
    inside_id: str
    wake: bool
    decided_by: str
    shadow: bool
    surprise_score: float
    novelty: float
    familiarity: float
    is_bridge: bool
    threshold: Optional[float]
    wake_percentile: float
    scorer_decision: Optional[bool]
    model_decision: Optional[bool]
    agreed: Optional[bool]
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            'inside_id': self.inside_id,
            'wake': self.wake,
            'decided_by': self.decided_by,
            'shadow': self.shadow,
            'surprise_score': round(self.surprise_score, 6),
            'novelty': round(self.novelty, 6),
            'familiarity': round(self.familiarity, 6),
            'is_bridge': self.is_bridge,
            'threshold': round(self.threshold, 6) if self.threshold is not None else None,
            'wake_percentile': self.wake_percentile,
            'scorer_decision': self.scorer_decision,
            'model_decision': self.model_decision,
            'agreed': self.agreed,
            'recorded_at': self.recorded_at,
        }


class SurpriseGate:
    """Gate that decides wakes by percentile-based surprise, with rule precedence and shadow mode."""

    def __init__(
        self,
        *,
        mode: str = 'surprise',
        shadow: bool = False,
        wake_percentile: float = 80.0,
        cold_start_threshold: float = 0.5,
        min_history: int = 5,
        rules: Sequence[Callable[[Mapping[str, Any]], Optional[bool]]] = (),
        model_gate: Optional[Callable[[Mapping[str, Any]], Union[bool, Mapping[str, Any]]]] = None,
    ) -> None:
        if mode not in ('surprise', 'model'):
            raise ValueError("mode must be 'surprise' or 'model'")
        if not 0.0 <= wake_percentile <= 100.0:
            raise ValueError('wake_percentile must be between 0 and 100')
        if type(min_history) is not int or min_history < 1:
            raise ValueError('min_history must be a positive integer')
        if (shadow or mode == 'model') and model_gate is None:
            raise ValueError('model_gate is required when mode is model or shadow is True')

        self.mode = mode
        self.shadow = bool(shadow)
        self.wake_percentile = float(wake_percentile)
        self.cold_start_threshold = float(cold_start_threshold)
        self.min_history = min_history
        self._rules = tuple(rules)
        self._model_gate = model_gate
        self._score_history: dict[str, list[float]] = {}
        self.decisions: list[GateDecision] = []

    @property
    def settings(self) -> dict[str, Any]:
        """Readable settings exposed to the inside."""
        return {
            'mode': self.mode,
            'shadow': self.shadow,
            'wake_percentile': self.wake_percentile,
            'cold_start_threshold': self.cold_start_threshold,
            'min_history': self.min_history,
        }

    def history_for(self, inside_id: str) -> list[float]:
        return list(self._score_history.get(inside_id, ()))

    def threshold_for(self, inside_id: str) -> float:
        """Compute the percentile threshold from this inside's own past scores."""
        history = self._score_history.get(inside_id, ())
        if len(history) < self.min_history:
            return self.cold_start_threshold
        return _percentile(history, self.wake_percentile)

    def _run_model(self, event: Mapping[str, Any]) -> bool:
        assert self._model_gate is not None
        outcome = self._model_gate(event)
        if isinstance(outcome, Mapping):
            return bool(outcome.get('wake'))
        return bool(outcome)

    def evaluate(
        self,
        inside_id: str,
        event: Mapping[str, Any],
        score: Union[ChunkScore, float],
        *,
        novelty: Optional[float] = None,
        familiarity: Optional[float] = None,
        is_bridge: Optional[bool] = None,
    ) -> GateDecision:
        """Evaluate an event with rule precedence, percentile surprise scoring, and optional shadow mode."""
        if isinstance(score, ChunkScore):
            surprise_val = float(score.surprise)
            novelty_val = float(score.novelty) if novelty is None else float(novelty)
            familiarity_val = float(score.familiarity) if familiarity is None else float(familiarity)
            bridge_val = score.is_bridge if is_bridge is None else bool(is_bridge)
        else:
            surprise_val = float(score)
            novelty_val = float(novelty) if novelty is not None else surprise_val
            familiarity_val = float(familiarity) if familiarity is not None else 0.0
            bridge_val = bool(is_bridge) if is_bridge is not None else False

        now = datetime.now(timezone.utc).isoformat()

        # 1. Rules always run first; if a rule decides, the scorer does not.
        for rule in self._rules:
            rule_result = rule(event)
            if rule_result is not None:
                decision = GateDecision(
                    inside_id=inside_id,
                    wake=bool(rule_result),
                    decided_by='rule',
                    shadow=self.shadow,
                    surprise_score=surprise_val,
                    novelty=novelty_val,
                    familiarity=familiarity_val,
                    is_bridge=bridge_val,
                    threshold=None,
                    wake_percentile=self.wake_percentile,
                    scorer_decision=None,
                    model_decision=None,
                    agreed=None,
                    recorded_at=now,
                )
                self.decisions.append(decision)
                return decision

        # 2. Shadow mode: both scorer and configured model decide; configured model acts.
        if self.shadow:
            threshold = self.threshold_for(inside_id)
            scorer_wake = (surprise_val >= threshold) or bridge_val
            self._score_history.setdefault(inside_id, []).append(surprise_val)
            model_wake = self._run_model(event)
            decision = GateDecision(
                inside_id=inside_id,
                wake=model_wake,
                decided_by='model',
                shadow=True,
                surprise_score=surprise_val,
                novelty=novelty_val,
                familiarity=familiarity_val,
                is_bridge=bridge_val,
                threshold=threshold,
                wake_percentile=self.wake_percentile,
                scorer_decision=scorer_wake,
                model_decision=model_wake,
                agreed=(scorer_wake == model_wake),
                recorded_at=now,
            )
            self.decisions.append(decision)
            return decision

        # 3. Active surprise mode.
        if self.mode == 'surprise':
            threshold = self.threshold_for(inside_id)
            scorer_wake = (surprise_val >= threshold) or bridge_val
            self._score_history.setdefault(inside_id, []).append(surprise_val)
            decision = GateDecision(
                inside_id=inside_id,
                wake=scorer_wake,
                decided_by='surprise',
                shadow=False,
                surprise_score=surprise_val,
                novelty=novelty_val,
                familiarity=familiarity_val,
                is_bridge=bridge_val,
                threshold=threshold,
                wake_percentile=self.wake_percentile,
                scorer_decision=scorer_wake,
                model_decision=None,
                agreed=None,
                recorded_at=now,
            )
            self.decisions.append(decision)
            return decision

        # 4. Active model mode (no shadow).
        model_wake = self._run_model(event)
        decision = GateDecision(
            inside_id=inside_id,
            wake=model_wake,
            decided_by='model',
            shadow=False,
            surprise_score=surprise_val,
            novelty=novelty_val,
            familiarity=familiarity_val,
            is_bridge=bridge_val,
            threshold=None,
            wake_percentile=self.wake_percentile,
            scorer_decision=None,
            model_decision=model_wake,
            agreed=None,
            recorded_at=now,
        )
        self.decisions.append(decision)
        return decision
