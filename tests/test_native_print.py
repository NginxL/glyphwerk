import base64

import pytest

from glyphwerk.codec.width import FontWidths
from glyphwerk.gates.native_print import check_native_prints
from glyphwerk.profile import GameProfile
from glyphwerk.rom.operations import sha256

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j/cUAAAAASUVORK5CYII=")


def test_native_print_gate_checks_complete_hashed_evidence(tmp_path):
    profile = GameProfile.from_dict({"schema_version": 1, "profile_id": "demo",
                                     "windows": {"menu": {"max_line_px": 120, "max_lines": 1}}})
    plan = {"cases": [{"id": "status", "window": "menu", "text": "Ready"}]}
    image = tmp_path / "proof.png"
    image.write_bytes(PNG)
    row = {"id": "status", "width_px": 32, "available_px": 40, "lines": 1, "scroll_expected": False,
           "text": "Ready", "image": image.name, "image_sha256": sha256(PNG)}
    rom = bytes(1024)

    def run(cases):
        return check_native_prints(rom, plan, {"rom_sha256": sha256(rom), "cases": cases}, profile, tmp_path)

    assert run([row]) == []
    assert "native overflow" in run([{**row, "width_px": 41}])[0]
    assert "rendered text differs" in run([{**row, "text": "Ready Ready"}])[0]
    assert "scroll or page" in run([{**row, "scroll_expected": True}])[0]
    with pytest.raises(ValueError, match="Missing cases"):
        run([])
    with pytest.raises(ValueError, match="inside the evidence directory"):
        run([{**row, "image": "../proof.png"}])
    image.write_bytes(b"not a PNG")
    with pytest.raises(ValueError, match="image hash or PNG signature"):
        run([row])


def test_pages_and_custom_widths_preserve_the_profile_limits(tmp_path):
    profile = GameProfile.from_dict({"schema_version": 1, "profile_id": "demo",
                                     "windows": {"menu": {"max_line_px": 80, "max_lines": 1}},
                                     "buffer_max_px": {"FD01": 100, "default": 60}})
    (tmp_path / "proof.png").write_bytes(PNG)
    row = {"id": "menu", "width_px": 32, "available_px": 80, "lines": 1,
           "image": "proof.png", "image_sha256": sha256(PNG)}
    rom = bytes(1024)

    def run(text, paging=False, expansion=None):
        text_out = text if expansion is None else expansion
        plan = {"cases": [{"id": "menu", "window": "menu", "text": text,
                           "expected_rendered": text_out, "scroll_expected": paging}]}
        receipt = {"rom_sha256": sha256(rom), "cases": [{**row, "text": text_out, "scroll_expected": paging}]}
        return check_native_prints(rom, plan, receipt, profile, tmp_path, fonts=FontWidths({}))

    assert run(r"A\pB", True) == []
    assert run("A[#FB]B", True) == []
    assert run(r"A\nB", True) == ["menu: static encoding or width"]
    assert run("[#FD01]", expansion="A") == ["menu: static encoding or width"]
