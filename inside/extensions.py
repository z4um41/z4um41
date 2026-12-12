"""Trusted inside application tools. Registration alone grants no permission.

Lifecycle supplies reviewed implementations; model text cannot import code or
register a handler. Outside applications do not use this registry.
"""
from dataclasses import dataclass
import hashlib
import json
from typing import Awaitable, Callable

from agent_context import assemble


def definition_sha256(definition: dict) -> str:
    """Bind a grant to the complete declared tool, not its Python handler.

    Format v1: SHA-256 of UTF-8 JSON, sorted object keys, no whitespace,
    literal Unicode (no normalization), finite numbers only. Array order and
    every declared field matter. Only JSON types and string object keys are
    accepted; Python coercions must not create ambiguous identities.
    """
    def check(value):
        if type(value) is dict:
            if any(type(key) is not str for key in value):
                raise ValueError('tool definition object keys must be strings')
            for item in value.values():
                check(item)
        elif type(value) is list:
            for item in value:
                check(item)
        elif value is not None and type(value) not in (str, int, float, bool):
            raise ValueError('tool definitions must contain only JSON values')

    check(definition)
    checked = assemble(self_text='', situation={}, tools=[definition], results=[])['tools'][0]
    encoded = json.dumps(checked, sort_keys=True, ensure_ascii=False,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class Extension:
    definition: dict
    invoke: Callable[[dict, str], Awaitable[str]]


def register(builtins, extensions):
    definitions = list(builtins)
    handlers = {}
    for extension in extensions:
        if not isinstance(extension, Extension) or not callable(extension.invoke):
            raise ValueError('inside extensions require a definition and callable implementation')
        definitions.append(extension.definition)
        # Validation below rejects duplicates, including replacement of a builtin.
        name = extension.definition.get('function', {}).get('name')
        handlers[name] = extension.invoke
    checked = assemble(self_text='', situation={}, tools=definitions, results=[])['tools']
    return checked, handlers
