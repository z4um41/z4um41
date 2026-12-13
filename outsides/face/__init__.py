"""Unified Voice & Web Face outside for ZAUM."""
from .app import create_face_app
from .brain import BrainReply, BrainTurn, PersonalFaceBrain, transcribe_audio_openai
from .dual_loop import (
    ContinuousFaceInside,
    FaceCostFloorDial,
    FaceDialOutcome,
    FaceDialRung,
    FaceEscalationNeeded,
    InterjectionDecision,
    TurnResolution,
)
from .elevenlabs import ElevenLabsVoicePipeline
from .handoff import HandoffNotConfiguredError, HostControlPlaneHandoff, OnboardingHandoffHook, StandaloneHandoff
from .pipeline import VALID_PIPELINES, create_pipeline
from .pots import ChallengeCard, PotsAuthError, PotsAuthPolicy
from .tools import FaceToolRegistry, ToolResult, ToolSpec, hash_passphrase, verify_passphrase_hash
from .turn_taking import TurnDecision, evaluate_turn_end
from .twilio import compute_twilio_signature, verify_twilio_signature

__all__ = [
    "BrainReply",
    "BrainTurn",
    "ChallengeCard",
    "ContinuousFaceInside",
    "ElevenLabsVoicePipeline",
    "FaceCostFloorDial",
    "FaceDialOutcome",
    "FaceDialRung",
    "FaceEscalationNeeded",
    "FaceToolRegistry",
    "HandoffNotConfiguredError",
    "HostControlPlaneHandoff",
    "InterjectionDecision",
    "OnboardingHandoffHook",
    "PersonalFaceBrain",
    "PotsAuthError",
    "PotsAuthPolicy",
    "StandaloneHandoff",
    "ToolResult",
    "ToolSpec",
    "TurnDecision",
    "TurnResolution",
    "VALID_PIPELINES",
    "compute_twilio_signature",
    "create_face_app",
    "create_pipeline",
    "evaluate_turn_end",
    "hash_passphrase",
    "transcribe_audio_openai",
    "verify_passphrase_hash",
    "verify_twilio_signature",
]
