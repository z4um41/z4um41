"""Actual tokenizer/template execution with a tiny local fixture, not provider inference."""
import hashlib
import json

import pytest

from context_window import LocalChatWindow, ContextOverflow
from tests.harness.network import no_network


@pytest.fixture
def artifacts(tmp_path):
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast
    tokenizer = Tokenizer(models.WordLevel({'[UNK]': 0, 'user': 1, 'hello': 2, 'assistant': 3, 'tool': 4}, unk_token='[UNK]'))
    tokenizer.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    wrapped = PreTrainedTokenizerFast(tokenizer_object=tokenizer, unk_token='[UNK]')
    wrapped.chat_template = ('{% for tool in tools or [] %}tool {{ tool.function.name }} {% endfor %}'
                             '{% for message in messages %}{{ message.role }} {{ message.content }} {% endfor %}'
                             '{% if add_generation_prompt %}assistant{% endif %}')
    wrapped.save_pretrained(tmp_path)
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in tmp_path.iterdir()}
    return tmp_path, hashes


def window(artifacts, tokens=10, response_format_source=None):
    with no_network():
        return LocalChatWindow(*artifacts, route='fixture/local/text', window_tokens=tokens,
                               source='Local fixture template and explicit test window; not a deployed provider',
                               response_format_source=response_format_source)


def test_counts_template_native_tools_and_output_reservation(artifacts):
    counter = window(artifacts, 5)
    payload = {'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 2}
    result = counter.require_fit(payload)
    assert (result['input_tokens'], result['output_tokens'], result['fits']) == (3, 2, True)
    payload['tools'] = [{'type': 'function', 'function': {'name': 'search', 'description': 'Find', 'parameters': {}}}]
    with pytest.raises(ContextOverflow) as caught:
        counter.require_fit(payload)
    assert caught.value.accounting['input_tokens'] == 5
    assert payload['messages'][0]['content'] == 'hello'  # No trimming to make it pass.


def test_final_quote_and_tool_result_text_change_accounting(artifacts):
    counter = window(artifacts, 100)
    payload = {'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 2}
    before = counter.measure(payload)
    payload['messages'][0]['content'] += ' quote cost source current tool result'
    after = counter.measure(payload)
    assert after['input_tokens'] == before['input_tokens'] + 6
    assert after['request_sha256'] != before['request_sha256']


def test_hash_mismatch_and_unpinned_files_fail_before_load(artifacts):
    path, hashes = artifacts
    (path/'tokenizer_config.json').write_text('{}')
    with pytest.raises(ValueError, match='hash mismatch'):
        window(artifacts)
    (path/'unexpected.json').write_text('{}')
    with pytest.raises(ValueError, match='manifest'):
        window(artifacts)


def test_unsupported_provider_options_and_multimodal_are_not_ignored(artifacts):
    counter = window(artifacts)
    payload = {'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 2}
    with pytest.raises(ValueError, match='options'):
        counter.measure({**payload, 'stop': ['user']})
    with pytest.raises(ValueError, match='named json_schema'):
        window(artifacts, response_format_source='r').measure({**payload, 'response_format': {'type': 'json_object'}})
    with pytest.raises(ValueError, match='text messages'):
        counter.measure({**payload, 'messages': [{'role': 'user', 'content': [{'type': 'image_url'}]}]})


SHAPE = {'response_format': {'type': 'json_schema', 'json_schema': {
    'name': 'turn', 'description': 'hello hello', 'schema': {'type': 'object'}, 'strict': True}}}


def schema_tokens(counter):
    section = ("\n\n# Response Formats\n\n## turn\n\n// hello hello\n"
               + json.dumps(SHAPE['response_format']['json_schema']['schema'], ensure_ascii=False))
    return len(counter.tokenizer.encode(section, add_special_tokens=False))


def test_a_response_format_is_refused_by_a_profile_without_a_verified_rule(artifacts):
    with pytest.raises(ValueError, match='options'):
        window(artifacts, 100).measure({'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 2, **SHAPE})


def test_the_schema_and_its_description_are_counted_whatever_the_template_renders(artifacts):
    counter = window(artifacts, 1000, response_format_source='fixture rule')
    payload = {'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 2}
    plain, shaped = counter.measure(payload), counter.measure({**payload, **SHAPE})
    assert shaped['input_tokens'] == plain['input_tokens'] + schema_tokens(counter)
    assert shaped['response_format'] == {'schema_tokens': schema_tokens(counter), 'source': 'fixture rule'}
    longer = json.loads(json.dumps(SHAPE))
    longer['response_format']['json_schema']['description'] = ' '.join(['hello'] * 3000)
    assert counter.measure({**payload, **longer})['input_tokens'] > shaped['input_tokens'] + 2000
    assert 'response_format' not in plain


def test_a_template_that_drops_messages_cannot_hide_the_schema(artifacts):
    path, _ = artifacts
    (path/'chat_template.jinja').write_text("{% if add_generation_prompt %}assistant{% endif %}")
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in path.iterdir()}
    counter = window((path, hashes), 1000, response_format_source='fixture rule')
    shaped = counter.measure({'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 2, **SHAPE})
    assert shaped['input_tokens'] == 1 + schema_tokens(counter)


def test_the_schema_decides_fit_at_the_window_boundary(artifacts):
    payload = {'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 2}
    probe = window(artifacts, 1000, response_format_source='fixture rule')
    needed = probe.measure(payload)['input_tokens'] + schema_tokens(probe) + 2
    assert window(artifacts, needed, response_format_source='r').measure({**payload, **SHAPE})['fits'] is True
    assert window(artifacts, needed - 1).measure(payload)['fits'] is True
    with pytest.raises(ContextOverflow):
        window(artifacts, needed - 1, response_format_source='r').require_fit({**payload, **SHAPE})


def test_template_rejection_is_an_explicit_unrenderable_request(artifacts):
    path, _ = artifacts
    template = path/'chat_template.jinja'
    assert template.is_file()
    template.write_text("{{ raise_exception('this profile rejects this role order') }}")
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in path.iterdir()}
    counter = window((path, hashes))
    with no_network(), pytest.raises(ValueError, match='pinned chat template cannot render.*role order'):
        counter.measure({'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 2})


def test_model_api_loads_pinned_profile_and_retains_real_overflow_accounting(artifacts):
    from apis.model import fit
    path, hashes = artifacts
    manifest = path.parent/(path.name + '-profiles.json')
    manifest.write_text(json.dumps({'fixture/local/text': {'directory': str(path), 'hashes': hashes,
        'window_tokens': 5, 'source': 'Offline fixture, not provider evidence'}}))
    with no_network():
        profiles = fit.load(manifest)
        payload = {'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 2}
        assert fit.check(profiles, 'fixture/local/text', payload)['fits']
        with pytest.raises(fit.Unfit) as refused:
            fit.check(profiles, 'fixture/local/text', {**payload, 'max_tokens': 3})
    entry = refused.value.entry()
    assert entry['unfit'] == 'overflow'
    assert (entry['fit']['input_tokens'], entry['fit']['output_tokens'], entry['fit']['window_tokens']) == (3, 3, 5)
    assert entry['fit']['artifact_manifest_sha256']
