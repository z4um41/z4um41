"""Tests for the zero-dependency QR SVG encoder and Owner Console pairing UI."""
from __future__ import annotations

import json
import pytest

from api import qr, ui


def test_qr_iso_format_and_reed_solomon_vectors():
    # ISO/IEC 18004 Table C.1: EC Level L + mask 0 -> 111011111000100
    assert qr._format_bits(0) == 0b111011111000100
    # ISO/IEC 18004 Annex I Reed-Solomon test vector (16 data cw, 10 ec cw)
    data = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17]
    assert qr._rs_remainder(data, 10) == [196, 35, 39, 119, 235, 215, 231, 226, 93, 23]


def test_qr_svg_renders_pairing_payload_and_v7_payload():
    payload = json.dumps(
        {"api": "https://zaum.example.com", "face": "https://zaum.example.com", "token": "tok_" + "a" * 40},
        separators=(",", ":"),
    )
    svg = qr.render_qr_svg(payload)
    assert svg.startswith("<svg ")
    assert svg.endswith("</svg>")
    assert 'fill="#ffffff"' in svg
    assert 'fill="#000000"' in svg

    # Version 7+ payload (>134 bytes)
    long_matrix = qr.encode_qr_matrix("x" * 160)
    assert len(long_matrix) == 49  # Version 8 (17 + 4*8)


def test_qr_rejects_oversize_payload():
    with pytest.raises(ValueError, match="too large"):
        qr.encode_qr_matrix("x" * 300)


def test_owner_console_html_includes_pair_phone_qr_modal():
    resp = ui.render_console_html(None)
    body = resp.body.decode("utf-8")
    assert "Pair Phone (QR)" in body
    assert "/v1/owner/pairing-qr" in body
    assert 'id="qr-modal"' in body
