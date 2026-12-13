"""The identity-bound birth grant; registering the definition grants no authority.

`DEFINITION` is preserved verbatim for existing grant digest bindings. First-class birth settings
(`inside_dial`, `outside_dial`, `role`, `cadence_s`, `can_birth`) and Matrix user profile dossier
rendering (`build_matrix_profile_dossier`) live alongside it for backward-compatible adoption.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math
import re
from typing import Any, Optional, Sequence, Union

from apis.model.dial import CostFloorDial

DEFINITION = {'type': 'function', 'function': {
    'name': 'birth_being',
    'description': 'Register and start a child from an identified message in your pair conversation.',
    'parameters': {'type': 'object', 'properties': {
        'operation': {'type': 'string', 'pattern': '^[A-Za-z0-9._:-]{1,200}$'},
        'being': {'type': 'string', 'pattern': '^[a-z][a-z0-9_]{0,62}$'},
        'parent': {'type': 'string', 'pattern': '^[a-z][a-z0-9_]{0,62}$'},
        'run_mode': {'type': 'string', 'enum': ['always'], 'default': 'always'},
        'conversation': {'type': 'object', 'properties': {'room_id': {'type': 'string'}, 'event_id': {'type': 'string'}},
                         'required': ['room_id', 'event_id'], 'additionalProperties': False},
        },
        'required': ['operation', 'being', 'parent', 'conversation'], 'additionalProperties': False}}}

_OPERATION_RE = re.compile(r'^[A-Za-z0-9._:-]{1,200}$')
_BEING_RE = re.compile(r'^[a-z][a-z0-9_]{0,62}$')

DialInput = Union[CostFloorDial, str, dict[str, Any], Sequence[dict[str, Any]], None]

_DIAL_SCHEMA: dict[str, Any] = {
    'oneOf': [
        {'type': 'string', 'minLength': 1},
        {
            'type': 'object',
            'properties': {
                'label': {'type': 'string', 'minLength': 1},
                'rungs': {'type': 'array', 'items': {'type': 'object'}},
            },
        },
        {'type': 'array', 'items': {'type': 'object'}},
    ]
}

BIRTH_SETTINGS_PROPERTIES: dict[str, Any] = {
    'inside_dial': copy.deepcopy(_DIAL_SCHEMA),
    'outside_dial': copy.deepcopy(_DIAL_SCHEMA),
    'role': {'type': 'string', 'minLength': 1, 'maxLength': 120},
    'cadence_s': {'type': 'number', 'exclusiveMinimum': 0},
    'can_birth': {'type': 'boolean', 'default': False},
}

EXTENDED_DEFINITION: dict[str, Any] = copy.deepcopy(DEFINITION)
EXTENDED_DEFINITION['function']['parameters']['properties'].update(copy.deepcopy(BIRTH_SETTINGS_PROPERTIES))


def _coerce_dial(value: DialInput, field_name: str) -> Optional[CostFloorDial]:
    if value is None:
        return None
    if isinstance(value, CostFloorDial):
        return value
    try:
        return CostFloorDial.from_profile_spec(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {field_name}: {exc}") from exc


def _validate_cadence(cadence_s: Optional[float]) -> Optional[float]:
    if cadence_s is None:
        return None
    if isinstance(cadence_s, bool) or not isinstance(cadence_s, (int, float)):
        raise ValueError("cadence_s must be a positive finite number")
    val = float(cadence_s)
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError(f"cadence_s must be finite and > 0, got {cadence_s!r}")
    return val


def _validate_role(role: Optional[str]) -> Optional[str]:
    if role is None:
        return None
    if not isinstance(role, str) or not role.strip():
        raise ValueError("role must be a non-empty string when provided")
    return role.strip()


@dataclass(frozen=True)
class BirthSettings:
    """First-class configuration settings attached to a being's birth request."""

    inside_dial: Optional[CostFloorDial] = None
    outside_dial: Optional[CostFloorDial] = None
    role: Optional[str] = None
    cadence_s: Optional[float] = None
    can_birth: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, 'inside_dial', _coerce_dial(self.inside_dial, 'inside_dial'))
        object.__setattr__(self, 'outside_dial', _coerce_dial(self.outside_dial, 'outside_dial'))
        object.__setattr__(self, 'role', _validate_role(self.role))
        object.__setattr__(self, 'cadence_s', _validate_cadence(self.cadence_s))
        if not isinstance(self.can_birth, bool):
            raise ValueError("can_birth must be a boolean")

    def to_dict(self) -> dict[str, Any]:
        return {
            'inside_dial': self.inside_dial.to_profile_label() if self.inside_dial else None,
            'outside_dial': self.outside_dial.to_profile_label() if self.outside_dial else None,
            'role': self.role,
            'cadence_s': self.cadence_s,
            'can_birth': self.can_birth,
        }

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "BirthSettings":
        if not data:
            return cls()
        if not isinstance(data, dict):
            raise ValueError(f"BirthSettings expects a dict, got {type(data).__name__}")
        return cls(
            inside_dial=data.get('inside_dial'),
            outside_dial=data.get('outside_dial'),
            role=data.get('role'),
            cadence_s=data.get('cadence_s'),
            can_birth=data.get('can_birth', False),
        )


@dataclass(frozen=True)
class BirthRequest:
    """Structured birth request supporting both legacy payloads and first-class dial/role settings."""

    operation: str
    being: str
    parent: str
    conversation: dict[str, str]
    run_mode: str = 'always'
    inside_dial: Optional[CostFloorDial] = None
    outside_dial: Optional[CostFloorDial] = None
    role: Optional[str] = None
    cadence_s: Optional[float] = None
    can_birth: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.operation, str) or not _OPERATION_RE.fullmatch(self.operation):
            raise ValueError(f"Invalid operation {self.operation!r}")
        if not isinstance(self.being, str) or not _BEING_RE.fullmatch(self.being):
            raise ValueError(f"Invalid being {self.being!r}")
        if not isinstance(self.parent, str) or not _BEING_RE.fullmatch(self.parent):
            raise ValueError(f"Invalid parent {self.parent!r}")
        if self.run_mode != 'always':
            raise ValueError(f"Unsupported run_mode {self.run_mode!r}; expected 'always'")
        if (not isinstance(self.conversation, dict)
                or set(self.conversation.keys()) != {'room_id', 'event_id'}
                or not all(isinstance(self.conversation[k], str) and self.conversation[k] for k in ('room_id', 'event_id'))):
            raise ValueError("conversation must contain non-empty 'room_id' and 'event_id' strings")
        object.__setattr__(self, 'conversation', dict(self.conversation))
        object.__setattr__(self, 'inside_dial', _coerce_dial(self.inside_dial, 'inside_dial'))
        object.__setattr__(self, 'outside_dial', _coerce_dial(self.outside_dial, 'outside_dial'))
        object.__setattr__(self, 'role', _validate_role(self.role))
        object.__setattr__(self, 'cadence_s', _validate_cadence(self.cadence_s))
        if not isinstance(self.can_birth, bool):
            raise ValueError("can_birth must be a boolean")

    @property
    def settings(self) -> BirthSettings:
        return BirthSettings(
            inside_dial=self.inside_dial,
            outside_dial=self.outside_dial,
            role=self.role,
            cadence_s=self.cadence_s,
            can_birth=self.can_birth,
        )

    def to_tool_payload(self, *, include_settings: bool = False) -> dict[str, Any]:
        """Serialize to the birth_being tool payload.

        With `include_settings=False` (default), returns the exact legacy `DEFINITION`-compatible payload.
        With `include_settings=True`, appends any configured dial/role/cadence/birth settings.
        """
        payload: dict[str, Any] = {
            'operation': self.operation,
            'being': self.being,
            'parent': self.parent,
            'run_mode': self.run_mode,
            'conversation': dict(self.conversation),
        }
        if include_settings:
            if self.inside_dial is not None:
                payload['inside_dial'] = self.inside_dial.to_profile_label()
            if self.outside_dial is not None:
                payload['outside_dial'] = self.outside_dial.to_profile_label()
            if self.role is not None:
                payload['role'] = self.role
            if self.cadence_s is not None:
                payload['cadence_s'] = self.cadence_s
            if self.can_birth:
                payload['can_birth'] = True
        return payload

    def to_matrix_profile_dossier(
        self,
        *,
        matrix_id: Optional[str] = None,
        display_name: Optional[str] = None,
    ) -> dict[str, Any]:
        return build_matrix_profile_dossier(
            self,
            matrix_id=matrix_id,
            display_name=display_name,
        )

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "BirthRequest":
        if not isinstance(payload, dict):
            raise ValueError(f"BirthRequest expects a dict, got {type(payload).__name__}")
        nested = payload.get('settings') if isinstance(payload.get('settings'), dict) else {}
        return cls(
            operation=payload['operation'],
            being=payload['being'],
            parent=payload['parent'],
            conversation=payload['conversation'],
            run_mode=payload.get('run_mode', 'always'),
            inside_dial=payload.get('inside_dial', nested.get('inside_dial')),
            outside_dial=payload.get('outside_dial', nested.get('outside_dial')),
            role=payload.get('role', nested.get('role')),
            cadence_s=payload.get('cadence_s', nested.get('cadence_s')),
            can_birth=payload.get('can_birth', nested.get('can_birth', False)),
        )


def _format_displayname(
    being: str,
    *,
    role: Optional[str],
    inside_label: Optional[str],
    outside_label: Optional[str],
) -> str:
    head = f"{being} ({role})" if role else being
    dial_parts: list[str] = []
    if inside_label:
        dial_parts.append(f"in: {inside_label}")
    if outside_label:
        dial_parts.append(f"out: {outside_label}")
    if dial_parts:
        return f"{head} [{' | '.join(dial_parts)}]"
    return head


def build_matrix_profile_dossier(
    being: Union[str, BirthRequest],
    *,
    matrix_id: Optional[str] = None,
    parent: Optional[str] = None,
    inside_dial: DialInput = None,
    outside_dial: DialInput = None,
    role: Optional[str] = None,
    cadence_s: Optional[float] = None,
    can_birth: Optional[bool] = None,
    run_mode: Optional[str] = None,
    display_name: Optional[str] = None,
) -> dict[str, Any]:
    """Build a structured Matrix user profile/dossier dictionary labeling a being's inside/outside dials.

    Accepts either a `BirthRequest` or explicit keyword arguments (or a `BirthRequest` with overrides).
    """
    if isinstance(being, BirthRequest):
        req = being
        being_name = req.being
        resolved_parent = parent if parent is not None else req.parent
        resolved_inside = _coerce_dial(inside_dial, 'inside_dial') if inside_dial is not None else req.inside_dial
        resolved_outside = _coerce_dial(outside_dial, 'outside_dial') if outside_dial is not None else req.outside_dial
        resolved_role = _validate_role(role) if role is not None else req.role
        resolved_cadence = _validate_cadence(cadence_s) if cadence_s is not None else req.cadence_s
        resolved_can_birth = req.can_birth if can_birth is None else can_birth
        resolved_run_mode = run_mode if run_mode is not None else req.run_mode
    else:
        if not isinstance(being, str) or not _BEING_RE.fullmatch(being):
            raise ValueError(f"Invalid being {being!r}")
        being_name = being
        resolved_parent = parent
        resolved_inside = _coerce_dial(inside_dial, 'inside_dial')
        resolved_outside = _coerce_dial(outside_dial, 'outside_dial')
        resolved_role = _validate_role(role)
        resolved_cadence = _validate_cadence(cadence_s)
        resolved_can_birth = False if can_birth is None else can_birth
        resolved_run_mode = 'always' if run_mode is None else run_mode

    if not isinstance(resolved_can_birth, bool):
        raise ValueError("can_birth must be a boolean")

    inside_label = resolved_inside.to_profile_label() if resolved_inside else None
    outside_label = resolved_outside.to_profile_label() if resolved_outside else None
    computed_displayname = (
        display_name.strip()
        if isinstance(display_name, str) and display_name.strip()
        else _format_displayname(
            being_name,
            role=resolved_role,
            inside_label=inside_label,
            outside_label=outside_label,
        )
    )

    dossier_block: dict[str, Any] = {
        'schema': 'zaum.being.profile.v1',
        'being': being_name,
        'parent': resolved_parent,
        'role': resolved_role,
        'run_mode': resolved_run_mode,
        'cadence_s': resolved_cadence,
        'can_birth': resolved_can_birth,
        'inside_dial': inside_label,
        'outside_dial': outside_label,
    }

    return {
        'displayname': computed_displayname,
        'being': being_name,
        'matrix_id': matrix_id,
        'parent': resolved_parent,
        'role': resolved_role,
        'run_mode': resolved_run_mode,
        'cadence_s': resolved_cadence,
        'can_birth': resolved_can_birth,
        'inside_dial': inside_label,
        'outside_dial': outside_label,
        'dials': {
            'inside': resolved_inside.to_profile_spec() if resolved_inside else None,
            'outside': resolved_outside.to_profile_spec() if resolved_outside else None,
        },
        'zaum.profile.dossier': dossier_block,
    }
