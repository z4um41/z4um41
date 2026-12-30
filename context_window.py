"""Count a text chat with pinned local rendering artifacts; no inference or truncation.

A profile proves fit only for a serving route that uses this exact rendering.
Runtime dispatch integration and history composition are separate required steps.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile


class ContextOverflow(ValueError):
    def __init__(self, accounting):
        self.accounting = accounting
        super().__init__(f"{accounting['route']}: {accounting['input_tokens']} input + "
                         f"{accounting['output_tokens']} output exceeds {accounting['window_tokens']} tokens")


class LocalChatWindow:
    def __init__(self, directory, hashes: dict, *, route: str, window_tokens: int, source: str,
                 response_format_source: str | None = None):
        if response_format_source is not None and (not isinstance(response_format_source, str)
                                                   or not response_format_source.strip()):
            raise ValueError('a response format rule needs the source it was verified from')
        if not route or not isinstance(route, str) or not source or not isinstance(source, str):
            raise ValueError('route and window/rendering source must be explicit')
        if type(window_tokens) is not int or window_tokens <= 0:
            raise ValueError('window_tokens must be a positive integer')
        if not isinstance(hashes, dict) or not {'tokenizer.json', 'tokenizer_config.json'} <= set(hashes):
            raise ValueError('pin tokenizer.json and tokenizer_config.json and every additional rendering file')
        directory = Path(directory)
        if {p.name for p in directory.iterdir()} != set(hashes):
            raise ValueError('artifact directory differs from its pinned file manifest')
        blobs = {}
        for name, digest in hashes.items():
            if Path(name).name != name or not (directory/name).is_file():
                raise ValueError('rendering artifacts must be flat files')
            data = (directory/name).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f'rendering artifact hash mismatch: {name}')
            blobs[name] = data
        from transformers import AutoTokenizer
        import transformers
        # Load the exact bytes verified above, not a mutable source path or a remote repository.
        with tempfile.TemporaryDirectory(prefix='zaum-tokenizer-') as copied:
            for name, data in blobs.items():
                (Path(copied)/name).write_bytes(data)
            self.tokenizer = AutoTokenizer.from_pretrained(copied, local_files_only=True, trust_remote_code=False)
        if not self.tokenizer.chat_template:
            raise ValueError('the pinned tokenizer has no chat template')
        self.route, self.window_tokens, self.source = route, window_tokens, source
        # Only a profile whose route's handling of a json_schema response format was checked measures one.
        self.response_format_source = response_format_source
        self.fingerprint = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
        self.library_version = transformers.__version__

    def measure(self, payload: dict) -> dict:
        allowed = {'messages', 'tools', 'max_tokens', 'temperature', 'top_p'}
        if self.response_format_source is not None:
            allowed.add('response_format')
        if not isinstance(payload, dict) or set(payload) - allowed:
            raise ValueError('payload contains options without a verified rendering rule')
        response_format = payload.get('response_format')
        if response_format is not None:
            schema = response_format.get('json_schema') if isinstance(response_format, dict) else None
            if (response_format.get('type') if isinstance(response_format, dict) else None) != 'json_schema' \
                    or not isinstance(schema, dict) or not isinstance(schema.get('name'), str) \
                    or not isinstance(schema.get('schema'), dict):
                raise ValueError('response_format is measured only as a named json_schema')
        messages, output = payload.get('messages'), payload.get('max_tokens')
        if not isinstance(messages, list) or not messages:
            raise ValueError('messages must be a nonempty list')
        if type(output) is not int or output <= 0:
            raise ValueError('max_tokens must be a positive integer')
        for message in messages:
            if not isinstance(message, dict) or not isinstance(message.get('content'), str):
                raise ValueError('this accounting profile supports text messages only')
            if set(message) - {'role', 'content'}:
                raise ValueError('message contains fields without a verified rendering rule')
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
        rendered = json.loads(canonical)
        from jinja2 import TemplateError
        try:
            tokens = self.tokenizer.apply_chat_template(rendered['messages'], tools=rendered.get('tools'), tokenize=True,
                                                       add_generation_prompt=True, truncation=False,
                                                       return_dict=False)
        except TemplateError as error:
            raise ValueError(f'pinned chat template cannot render this request: {error}') from error
        if not isinstance(tokens, list) or any(type(n) is not int for n in tokens):
            raise ValueError('tokenizer did not return one token sequence')
        input_tokens, schema_tokens = len(tokens), None
        if response_format is not None:
            # The route writes the schema into the prompt as gpt-oss's harmony format does, at the end of the
            # developer message: "# Response Formats", "## <name>", "// <description>", then the schema as JSON with
            # standard spacing. The profile's response_format_source records the provider measurements this was
            # checked against. It is added to the rendered count rather than rendered through the template, which
            # may drop a message it doesn't expect.
            js = rendered['response_format']['json_schema']
            section = (f"\n\n# Response Formats\n\n## {js['name']}\n\n"
                       + (f"// {js['description']}\n" if js.get('description') else "")
                       + json.dumps(js['schema'], ensure_ascii=False))
            schema_tokens = len(self.tokenizer.encode(section, add_special_tokens=False))
            input_tokens += schema_tokens
        return {'route': self.route, 'input_tokens': input_tokens, 'output_tokens': output,
                'window_tokens': self.window_tokens, 'fits': input_tokens + output <= self.window_tokens,
                'source': self.source, 'artifact_manifest_sha256': self.fingerprint,
                'transformers_version': self.library_version,
                'request_sha256': hashlib.sha256(canonical.encode()).hexdigest(),
                **({'response_format': {'schema_tokens': schema_tokens, 'source': self.response_format_source}}
                   if response_format is not None else {})}

    def require_fit(self, payload: dict) -> dict:
        accounting = self.measure(payload)
        if not accounting['fits']:
            raise ContextOverflow(accounting)
        return accounting
