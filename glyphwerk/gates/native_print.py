"""Check local evidence exported by a game-specific native printer probe."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from glyphwerk.codec.pcs import encode
from glyphwerk.codec.width import FontWidths
from glyphwerk.profile import GameProfile
from glyphwerk.rom.operations import sha256


def _integer(value: object, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"Expected integer >= {minimum}, got {value!r}")
    return value


def check_native_prints(
    rom: bytes,
    plan: Mapping,
    receipt: Mapping,
    profile: GameProfile,
    evidence_directory: Path,
    *,
    fonts: FontWidths | None = None,
) -> list[str]:
    """Validate complete, ROM-bound evidence. The runtime adapter produces the measurements."""
    profile.require_verified_rom(rom)
    if receipt.get("rom_sha256") != sha256(rom):
        raise ValueError("Print receipt ROM SHA-256 does not match")
    plan_cases = plan["cases"]
    expected = {case["id"]: case for case in plan_cases}
    rows = receipt["cases"]
    actual = {case["id"]: case for case in rows}
    if not expected or len(expected) != len(plan_cases) or len(actual) != len(rows):
        raise ValueError("Empty print plan or duplicate case IDs")
    if expected.keys() != actual.keys():
        raise ValueError(f"Missing cases: {sorted(expected.keys() - actual.keys())}; "
                         f"unplanned cases: {sorted(actual.keys() - expected.keys())}")
    glyph_widths = (fonts or FontWidths.load()).width_by_byte
    fonts = FontWidths(glyph_widths, profile.buffer_max_px)
    evidence_directory = evidence_directory.resolve()
    findings = []
    for key, case in expected.items():
        window = profile.windows[case["window"]]
        raw, unencodable = encode(case["text"])
        pages = fonts.measure_pages(raw, paginate=case.get("scroll_expected", False))
        if unencodable or any(len(page) > window.max_lines or max(page) > window.max_line_px for page in pages):
            findings.append(f"{key}: static encoding or width")
        render = actual[key]
        image = (evidence_directory / render["image"]).resolve()
        if not image.is_relative_to(evidence_directory) or image.suffix.lower() != ".png":
            raise ValueError(f"{key}: expected a PNG inside the evidence directory")
        image_bytes = image.read_bytes()
        if not image_bytes.startswith(b"\x89PNG\r\n\x1a\n") or sha256(image_bytes) != render["image_sha256"]:
            raise ValueError(f"{key}: image hash or PNG signature differs")
        width = _integer(render["width_px"], minimum=1)
        available = _integer(render["available_px"], minimum=1)
        lines = _integer(render["lines"], minimum=1)
        if width > min(available, window.max_line_px) or lines > window.max_lines:
            findings.append(f"{key}: native overflow ({width}/{available} px, {lines} lines)")
        if render.get("text") != case.get("expected_rendered", case["text"]):
            findings.append(f"{key}: rendered text differs")
        if render.get("scroll_expected") is not case.get("scroll_expected", False):
            findings.append(f"{key}: scroll or page behavior differs")
    return findings
