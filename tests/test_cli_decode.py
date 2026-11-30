"""`glyphwerk decode` reports invalid hex as a one-line error instead of a traceback (issue #28)."""
from __future__ import annotations

import subprocess
import sys

import pytest

from glyphwerk.cli import main
from glyphwerk.codec.pcs import decode, encode


@pytest.mark.parametrize("bad", ["zz", "B", "BB C", "0xBB", "BB-CC", "GG"])
def test_invalid_hex_returns_2_with_one_line_error(bad, capsys):
    assert main(["decode", bad]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err == f"error: not valid hex: {bad}\n"


def test_empty_input_is_still_valid(capsys):
    assert main(["decode", ""]) == 0
    out, err = capsys.readouterr()
    assert out == "\n"
    assert err == ""


@pytest.mark.parametrize("hexstr", ["BBCCDD", "bb cc dd", "BB CC DD FF", " BB  CC "])
def test_valid_hex_behaves_as_before(hexstr, capsys):
    assert main(["decode", hexstr]) == 0
    out, err = capsys.readouterr()
    assert out == decode(bytes.fromhex(hexstr.replace(" ", ""))) + "\n"
    assert err == ""


def test_round_trip_with_encode(capsys):
    raw, bad = encode("Hallo")
    assert bad == []
    assert main(["decode", raw.hex(" ").upper()]) == 0
    assert capsys.readouterr().out == "Hallo\n"


def test_no_traceback_from_the_command_line():
    proc = subprocess.run(
        [sys.executable, "-m", "glyphwerk.cli", "decode", "zz"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert proc.stdout == ""
    assert proc.stderr == "error: not valid hex: zz\n"
    assert "Traceback" not in proc.stderr
