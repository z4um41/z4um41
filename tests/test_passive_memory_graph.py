"""Tests for the per-searcher passive memory graph, scoring, walks, and surprise gate."""
import math
import pytest

from history.graph import (
    Chunk,
    DEFAULT_DECAY,
    DEFAULT_EDGES_PER_CHUNK,
    DEFAULT_HOPS,
    DEFAULT_RECENCY_WINDOW,
    PassiveMemoryGraph,
    SurpriseGate,
    cosine_distance,
)
from history.recall import graph_retrieve


def _unit(x, y, z=0.0):
    norm = math.sqrt(x * x + y * y + z * z)
    return (x / norm, y / norm, z / norm)


def test_exact_and_similar_edges_written_bidirectionally_at_index_time():
    graph = PassiveMemoryGraph()
    graph.register_searcher('@alice:example', visible_rooms=['!room:example'])

    c1 = Chunk(
        chunk_id='c1',
        event_id='$e1',
        room_id='!room:example',
        sender='@alice:example',
        text='Root message about orbital mechanics',
        embedding=_unit(1.0, 0.0),
        cited_sources=('https://example.test/paper-1',),
    )
    c2 = Chunk(
        chunk_id='c2',
        event_id='$e2',
        room_id='!room:example',
        sender='@bob:example',
        thread='$e1',
        reply_to='$e1',
        mentions=('@alice:example',),
        cited_sources=('https://example.test/paper-1',),
        text='Reply about orbital mechanics',
        embedding=_unit(0.98, 0.2),
    )
    c3 = Chunk(
        chunk_id='c3',
        event_id='$e3',
        room_id='!room:example',
        sender='@alice:example',
        thread='$e1',
        text='Follow-up in same thread by same sender',
        embedding=_unit(0.0, 1.0),
    )

    graph.add_chunk(c1)
    graph.add_chunk(c2)
    graph.add_chunk(c3)

    # Exact edges on c2 -> c1
    c2_kinds = {(e.target, e.kind) for e in graph.neighbors('@alice:example', 'c2')}
    assert ('c1', 'reply_to') in c2_kinds
    assert ('c1', 'thread') in c2_kinds
    assert ('c1', 'mention') in c2_kinds
    assert ('c1', 'cited_source') in c2_kinds
    assert ('c1', 'similar') in c2_kinds

    # Bidirectional write-time update: older chunk c1 lists c2 as a similar neighbor without re-searching.
    c1_similar = [e for e in graph.neighbors('@alice:example', 'c1', kinds=['similar'])]
    assert len(c1_similar) == 1
    assert c1_similar[0].target == 'c2'
    assert c1_similar[0].distance == pytest.approx(cosine_distance(c1.embedding, c2.embedding))

    # same_sender and thread edges between c1 and c3
    c1_to_c3 = {e.kind for e in graph.neighbors('@alice:example', 'c1') if e.target == 'c3'}
    assert 'same_sender' in c1_to_c3
    assert 'thread' in c1_to_c3
    assert 'similar' not in c1_to_c3  # orthogonal embeddings


def test_rebuild_similar_edges_on_embedding_model_change_preserves_exact_edges():
    graph = PassiveMemoryGraph(embedding_model='embed-v1')
    graph.register_searcher('@alice:example', visible_rooms=['!room:example'])

    graph.add_chunk(Chunk('c1', event_id='$e1', room_id='!room:example', embedding=_unit(1, 0)))
    graph.add_chunk(Chunk('c2', event_id='$e2', room_id='!room:example', reply_to='$e1', embedding=_unit(0, 1)))
    graph.add_chunk(Chunk('c3', event_id='$e3', room_id='!room:example', embedding=_unit(0.99, 0.1)))

    # Initially c1 is similar to c3, not c2.
    assert [e.target for e in graph.neighbors('@alice:example', 'c1', kinds=['similar'])] == ['c3']
    assert [e.target for e in graph.neighbors('@alice:example', 'c1', kinds=['reply_to'])] == ['c2']

    # Embedding model changes: now c1 and c2 are close, c3 is far.
    report = graph.rebuild_similar_edges(
        'embed-v2',
        {
            'c1': _unit(1, 0),
            'c2': _unit(0.99, 0.1),
            'c3': _unit(0, 1),
        },
    )
    assert report['embedding_model'] == 'embed-v2'
    assert graph.embedding_model == 'embed-v2'
    assert [e.target for e in graph.neighbors('@alice:example', 'c1', kinds=['similar'])] == ['c2']
    assert [e.target for e in graph.neighbors('@alice:example', 'c1', kinds=['reply_to'])] == ['c2']


def test_per_searcher_visibility_isolation_hidden_chunk_changes_zero_outputs():
    """A hidden near match must not alter any neighbor, score, cluster, bridge, path, or count."""
    def build_graph(*, include_hidden: bool):
        g = PassiveMemoryGraph()
        g.register_searcher('@alice:example', visible_rooms=['!shared:example'])
        g.register_searcher('@bob:example', visible_rooms=['!shared:example', '!secret:example'])

        g.add_chunk(Chunk('s1', event_id='$s1', room_id='!shared:example', text='topic A1', embedding=_unit(1.0, 0.0)))
        g.add_chunk(Chunk('s2', event_id='$s2', room_id='!shared:example', text='topic A2', embedding=_unit(0.95, 0.3)))
        g.add_chunk(Chunk('s3', event_id='$s3', room_id='!shared:example', text='topic B1', embedding=_unit(0.0, 1.0)))

        if include_hidden:
            # Exact embedding match to s1, plus a hidden bridge between A and B, in !secret:example!
            g.add_chunk(Chunk(
                'hidden_twin',
                event_id='$ht',
                room_id='!secret:example',
                reply_to='$s1',
                text='secret twin of s1',
                embedding=_unit(1.0, 0.0),
            ))
            g.add_chunk(Chunk(
                'hidden_bridge',
                event_id='$hb',
                room_id='!secret:example',
                text='secret bridge between A and B',
                embedding=_unit(0.707, 0.707),
            ))

        g.record_loaded_context('@alice:example', ['s3'])
        g.add_chunk(Chunk('s4', event_id='$s4', room_id='!shared:example', text='recalls A', embedding=_unit(0.99, 0.1)))
        return g

    without_hidden = build_graph(include_hidden=False)
    with_hidden = build_graph(include_hidden=True)

    # For @alice:example, every single output must be bit-for-bit identical.
    assert with_hidden.visible_chunk_ids('@alice:example') == without_hidden.visible_chunk_ids('@alice:example')
    assert 'hidden_twin' not in with_hidden.visible_chunk_ids('@alice:example')
    assert 'hidden_bridge' not in with_hidden.visible_chunk_ids('@alice:example')

    for cid in without_hidden.visible_chunk_ids('@alice:example'):
        assert with_hidden.neighbors('@alice:example', cid) == without_hidden.neighbors('@alice:example', cid)

    assert with_hidden.clusters('@alice:example') == without_hidden.clusters('@alice:example')
    assert with_hidden.score_chunk('@alice:example', 's4') == without_hidden.score_chunk('@alice:example', 's4')
    assert with_hidden.wake('@alice:example', ['s3', 's4']) == without_hidden.wake('@alice:example', ['s3', 's4'])

    # Meanwhile, @bob:example CAN see the secret room and sees the hidden bridge joining clusters.
    assert 'hidden_twin' in with_hidden.visible_chunk_ids('@bob:example')
    assert with_hidden.detect_bridge('@bob:example', 'hidden_bridge') is not None


def test_two_searchers_one_message_compute_independent_scores_and_clusters():
    graph = PassiveMemoryGraph()
    graph.register_searcher('@alice:example', visible_rooms=['!shared:example', '!alice-room:example'])
    graph.register_searcher('@bob:example', visible_rooms=['!shared:example', '!bob-room:example'])

    # Alice has prior memory of topic X in her own room; Bob does not.
    graph.add_chunk(Chunk('a_mem', room_id='!alice-room:example', embedding=_unit(1.0, 0.0)))
    graph.add_chunk(Chunk('b_mem', room_id='!bob-room:example', embedding=_unit(0.0, 1.0)))

    # Both receive the same shared event about topic X.
    graph.add_chunk(Chunk('shared_msg', event_id='$m1', room_id='!shared:example', embedding=_unit(0.99, 0.1)))

    alice_score = graph.score_chunk('@alice:example', 'shared_msg')
    bob_score = graph.score_chunk('@bob:example', 'shared_msg')

    assert alice_score.classification == 'reminds'
    assert alice_score.familiarity > 0.9
    assert bob_score.classification == 'news'
    assert bob_score.familiarity < 0.2


def test_two_tier_private_being_graph_isolation():
    graph = PassiveMemoryGraph()
    graph.register_searcher('skywatch:outside', visible_rooms=['!own:example'], being='skywatch', can_read_private=True)
    graph.register_searcher('skywatch:inside', visible_rooms=['!own:example', '!shared:example'], being='skywatch', can_read_private=True)
    graph.register_searcher('other:inside', visible_rooms=['!shared:example'], being='other', can_read_private=True)

    # Shared chunk visible to both skywatch:inside and other:inside.
    graph.add_chunk(Chunk('shared_1', event_id='$sh1', room_id='!shared:example', text='shared note', embedding=_unit(1.0, 0.0)))

    # Skywatch's outside ingests raw chunks + pair dialogue into skywatch's private graph.
    graph.add_chunk(Chunk(
        'priv_raw_1',
        event_id='$pr1',
        tier='private',
        owner_being='skywatch',
        source='outside-ingest',
        text='raw ADS-B track near runway',
        embedding=_unit(1.0, 0.0),
    ))
    graph.add_chunk(Chunk(
        'priv_dlg_1',
        event_id='$dialogue-1',
        tier='private',
        owner_being='skywatch',
        source='own-dialogue',
        reply_to='$pr1',
        text='inside asked outside about that runway track',
        embedding=_unit(0.0, 1.0),
    ))
    graph.add_chunk(Chunk(
        'priv_new',
        event_id='$pr2',
        tier='private',
        owner_being='skywatch',
        source='outside-ingest',
        text='another runway track',
        embedding=_unit(0.99, 0.1),
    ))

    # Skywatch's outside recalls from its being's own private graph with two-hop path to pair dialogue.
    wake = graph.wake('skywatch:outside', ['priv_new'], tier='private')
    assert wake.classifications['reminds'] == ('priv_new',)
    hit_ids = [h.chunk_id for h in wake.walk.results]
    assert hit_ids == ['priv_raw_1', 'priv_dlg_1']
    dlg_hit = next(h for h in wake.walk.results if h.chunk_id == 'priv_dlg_1')
    assert dlg_hit.path_tokens == ('priv_new', 'similar', 'priv_raw_1', 'reply_to', 'priv_dlg_1')

    # Paired inside can also read skywatch's private graph.
    assert 'priv_raw_1' in graph.visible_chunk_ids('skywatch:inside', tier='private')

    # Zero cross-edges between private and shared graphs (even for skywatch:inside!).
    assert graph.neighbors('skywatch:inside', 'shared_1', tier='shared') == []
    assert 'priv_raw_1' not in graph.visible_chunk_ids('skywatch:inside', tier='shared')

    # Another being cannot read skywatch's private graph and its shared graph is completely unaffected.
    with pytest.raises(PermissionError):
        graph.visible_chunk_ids('other:inside', tier='private', owner_being='skywatch')
    with pytest.raises(PermissionError):
        graph.wake('other:inside', ['priv_new'], tier='private', owner_being='skywatch')
    assert graph.visible_chunk_ids('other:inside', tier='shared') == ['shared_1']
    assert graph.neighbors('other:inside', 'shared_1', tier='shared') == []


def test_novelty_familiarity_classification_and_recency_window():
    graph = PassiveMemoryGraph(recency_window=DEFAULT_RECENCY_WINDOW)
    graph.register_searcher('@alice:example', visible_rooms=['!room:example'])

    # Old memory on topic A
    graph.add_chunk(Chunk('old_a', room_id='!room:example', text='old topic A', embedding=_unit(1, 0, 0)))

    # Recent context has topic B
    graph.add_chunk(Chunk('recent_b', room_id='!room:example', text='recent topic B', embedding=_unit(0, 1, 0)))
    graph.record_loaded_context('@alice:example', ['recent_b'])

    # 1. Redundant: repeats recent topic B
    graph.add_chunk(Chunk('repeat_b', room_id='!room:example', text='still topic B', embedding=_unit(0, 1, 0)))
    score_redundant = graph.score_chunk('@alice:example', 'repeat_b')
    assert score_redundant.classification == 'redundant'
    assert score_redundant.novelty == 0.0

    # 2. Reminds: unlike recent B, close to old_a -> becomes passive query
    graph.add_chunk(Chunk('recall_a', room_id='!room:example', text='back to topic A', embedding=_unit(0.99, 0.1, 0)))
    score_reminds = graph.score_chunk('@alice:example', 'recall_a')
    assert score_reminds.classification == 'reminds'
    assert score_reminds.novelty > 0.8
    assert score_reminds.familiarity > 0.9

    # 3. News: unlike recent B AND unlike anything in memory (orthogonal Z axis)
    graph.add_chunk(Chunk('brand_new_c', room_id='!room:example', text='brand new topic C', embedding=_unit(0, 0, 1)))
    score_news = graph.score_chunk('@alice:example', 'brand_new_c')
    assert score_news.classification == 'news'
    assert score_news.novelty == pytest.approx(1.0)
    assert score_news.familiarity == pytest.approx(0.0)

    # 4. Verify recency window N=5: push 5 unrelated contexts so recent_b ages out
    for idx in range(DEFAULT_RECENCY_WINDOW):
        cid = f'filler_{idx}'
        graph.add_chunk(Chunk(cid, room_id='!room:example', embedding=_unit(0, 0, 1)))
        graph.record_loaded_context('@alice:example', [cid])

    graph.add_chunk(Chunk('b_returns', room_id='!room:example', embedding=_unit(0, 1, 0)))
    score_b_returns = graph.score_chunk('@alice:example', 'b_returns')
    assert score_b_returns.classification == 'reminds'
    assert score_b_returns.novelty == pytest.approx(1.0)


def test_bridge_detection_across_unconnected_clusters():
    graph = PassiveMemoryGraph()
    graph.register_searcher('@alice:example', visible_rooms=['!room:example'])

    # Cluster 1 (X axis)
    graph.add_chunk(Chunk('a1', room_id='!room:example', embedding=_unit(1.0, 0.0)))
    graph.add_chunk(Chunk('a2', room_id='!room:example', embedding=_unit(0.98, 0.2)))
    # Cluster 2 (Y axis)
    graph.add_chunk(Chunk('b1', room_id='!room:example', embedding=_unit(0.0, 1.0)))
    graph.add_chunk(Chunk('b2', room_id='!room:example', embedding=_unit(0.2, 0.98)))

    clusters_before = graph.clusters('@alice:example')
    assert clusters_before['a1'] == clusters_before['a2']
    assert clusters_before['b1'] == clusters_before['b2']
    assert clusters_before['a1'] != clusters_before['b1']

    # Bridge chunk sits between X and Y (cosine distance ~0.293 <= 0.5 to both clusters)
    bridges_at_write = graph.add_chunk(Chunk('bridge_ab', room_id='!room:example', embedding=_unit(0.707, 0.707)))
    bridge = bridges_at_write['@alice:example']
    assert bridge is not None
    assert bridge.chunk_id == 'bridge_ab'
    assert set(bridge.clusters) == {clusters_before['a1'], clusters_before['b1']}

    # Wake reports the bridge in passive memory
    wake = graph.wake('@alice:example', ['bridge_ab'])
    assert len(wake.bridges) == 1
    assert wake.bridges[0].chunk_id == 'bridge_ab'
    assert wake.scores['bridge_ab'].is_bridge is True

    # A later chunk in the now-connected graph is NOT reported as a new bridge
    later = graph.add_chunk(Chunk('after_bridge', room_id='!room:example', embedding=_unit(0.7, 0.71)))
    assert later['@alice:example'] is None


def test_bounded_walk_paths_decay_and_hop_limit():
    graph = PassiveMemoryGraph()
    graph.register_searcher('@alice:example', visible_rooms=['!room:example'])

    # Chain: start --similar--> x --reply_to--> y --reply_to--> z
    graph.add_chunk(Chunk('x', event_id='$x', room_id='!room:example', text='X', embedding=_unit(1.0, 0.0)))
    graph.add_chunk(Chunk('y', event_id='$y', room_id='!room:example', text='Y', reply_to='$x', embedding=_unit(0.0, 1.0)))
    graph.add_chunk(Chunk('z', event_id='$z', room_id='!room:example', text='Z', reply_to='$y', embedding=_unit(0.0, 0.0, 1.0)))
    graph.add_chunk(Chunk('start', event_id='$start', room_id='!room:example', text='Start', embedding=_unit(1.0, 0.0)))

    walk = graph.walk('@alice:example', ['start'])
    assert walk.settings == {
        'hops': DEFAULT_HOPS,
        'edges_per_chunk': DEFAULT_EDGES_PER_CHUNK,
        'decay': DEFAULT_DECAY,
    }
    assert walk.limit_reached is True
    assert walk.stopped_by == 'hop_limit:2'

    # Reaches X (hop 1) and Y (hop 2), stops before Z (hop 3)
    by_id = {hit.chunk_id: hit for hit in walk.results}
    assert set(by_id) == {'x', 'y'}
    assert by_id['x'].hop == 1
    assert by_id['x'].score == pytest.approx(0.5)
    assert by_id['x'].path_tokens == ('start', 'similar', 'x')

    assert by_id['y'].hop == 2
    assert by_id['y'].score == pytest.approx(0.25)
    assert by_id['y'].path_tokens == ('start', 'similar', 'x', 'reply_to', 'y')
    assert [e.kind for e in by_id['y'].path] == ['similar', 'reply_to']


def test_incremental_wake_diffs_and_scores_only_new_events():
    graph = PassiveMemoryGraph()
    graph.register_searcher('@alice:example', visible_rooms=['!room:example'])

    graph.add_chunk(Chunk('e1', event_id='$e1', room_id='!room:example', embedding=_unit(1, 0, 0)))
    graph.add_chunk(Chunk('e2', event_id='$e2', room_id='!room:example', embedding=_unit(0, 1, 0)))
    graph.record_loaded_context('@alice:example', ['$e1', '$e2'])

    # One new message arrives in an otherwise unchanged room
    graph.add_chunk(Chunk('e3', event_id='$e3', room_id='!room:example', embedding=_unit(0, 0, 1)))
    wake = graph.wake('@alice:example', ['$e1', '$e2', '$e3'])

    assert wake.new_event_ids == ('e3',)
    assert wake.unchanged_event_ids == ('e1', 'e2')
    assert wake.scored_count == 1
    assert set(wake.scores) == {'e3'}
    assert wake.classifications['news'] == ('e3',)


def test_surprise_gate_rules_percentiles_and_shadow_mode():
    model_calls = []

    def fake_model_gate(event):
        model_calls.append(event['event_id'])
        return event.get('model_says_wake', False)

    def mention_rule(event):
        if event.get('direct_mention'):
            return True
        return None

    gate = SurpriseGate(
        mode='model',
        shadow=True,
        wake_percentile=80.0,
        cold_start_threshold=0.5,
        min_history=4,
        rules=[mention_rule],
        model_gate=fake_model_gate,
    )
    assert gate.settings['wake_percentile'] == 80.0
    assert gate.settings['shadow'] is True

    # 1. Rule matches first: scorer and model do not decide.
    d_rule = gate.evaluate('prime', {'event_id': '$r1', 'direct_mention': True}, score=0.1)
    assert d_rule.wake is True
    assert d_rule.decided_by == 'rule'
    assert d_rule.scorer_decision is None
    assert d_rule.model_decision is None
    assert model_calls == []

    # 2. Shadow mode: both scorer and model decide; configured model acts and both are recorded.
    # Feed 4 low-surprise events to build history.
    for i, val in enumerate((0.1, 0.2, 0.3, 0.4)):
        d = gate.evaluate('prime', {'event_id': f'$h{i}', 'model_says_wake': False}, score=val)
        assert d.shadow is True
        assert d.decided_by == 'model'
        assert d.wake is False
        assert d.scorer_decision is False
        assert d.model_decision is False
        assert d.agreed is True

    # Now percentile threshold (80th pct of [0.1, 0.2, 0.3, 0.4] = 0.34).
    # Event with surprise=0.9: scorer says True, model says False -> model acts (False), disagreement recorded!
    d_disagree = gate.evaluate(
        'prime',
        {'event_id': '$spike', 'model_says_wake': False},
        score=0.9,
        novelty=0.95,
        familiarity=0.1,
    )
    assert d_disagree.threshold == pytest.approx(0.34)
    assert d_disagree.scorer_decision is True
    assert d_disagree.model_decision is False
    assert d_disagree.wake is False  # configured model gate acts in shadow mode
    assert d_disagree.agreed is False
    assert d_disagree.decided_by == 'model'
    assert len(gate.decisions) == 6

    # 3. Active surprise mode (shadow=False): scorer acts directly; bridges wake even below threshold.
    active_gate = SurpriseGate(mode='surprise', shadow=False, wake_percentile=80.0, cold_start_threshold=0.8)
    d_bridge = active_gate.evaluate('prime', {'event_id': '$br'}, score=0.2, is_bridge=True)
    assert d_bridge.wake is True
    assert d_bridge.decided_by == 'surprise'
    assert d_bridge.scorer_decision is True
    assert d_bridge.model_decision is None


def test_recall_graph_retrieve_integration_hook():
    graph = PassiveMemoryGraph()
    graph.register_searcher('@alice:example', visible_rooms=['!room:example'])

    graph.add_chunk(Chunk('m1', event_id='$m1', room_id='!room:example', text='older topic', embedding=_unit(1, 0)))
    graph.add_chunk(Chunk('m2', event_id='$m2', room_id='!room:example', text='recent unrelated', embedding=_unit(0, 1)))
    graph.record_loaded_context('@alice:example', ['$m2'])

    graph.add_chunk(Chunk('m3', event_id='$m3', room_id='!room:example', text='mentions older topic', embedding=_unit(0.99, 0.1)))
    result = graph_retrieve(
        graph,
        '@alice:example',
        [{'event_id': '$m2'}, {'event_id': '$m3'}],
    )
    assert result['status'] == 'ok'
    assert result['kind'] == 'recalled_history_not_new_observation'
    assert result['new_event_ids'] == ['m3']
    assert result['unchanged_event_ids'] == ['m2']
    assert result['classifications']['reminds'] == ['m3']
    assert len(result['matches']) == 1
    assert result['matches'][0]['chunk_id'] == 'm1'
    assert result['matches'][0]['path_tokens'] == ['m3', 'similar', 'm1']
