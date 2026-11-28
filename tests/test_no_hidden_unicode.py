"""The repository must not contain invisible or direction-changing Unicode characters.

Such characters can hide code from reviewers ("Trojan Source") or hide instructions aimed at
AI review tools. See CONTRIBUTING.md, "Using AI tools", rule 6.
"""
from __future__ import annotations

import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {".py", ".md", ".json", ".toml", ".yml", ".yaml", ".txt", ".cfg", ".ini", ".lua", ".js", ".html", ""}
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", "build", "dist"}

# Every character in Unicode category Cf (format characters: zero-width, bidi marks incl. U+061C ALM,
# embeddings, overrides, isolates, BOM, soft hyphen, tag characters, ...) is forbidden. In addition:
FORBIDDEN_EXTRA = {
    0x2028, 0x2029, 0x0085,  # line/paragraph separator, next line: editors show a line break, Python does not
    0x115F, 0x1160, 0x3164, 0xFFA0,  # Hangul fillers (category Lo, but render as nothing)
    *range(0xFE00, 0xFE0F),  # variation selectors 1-15
    *range(0xE0100, 0xE01F0),  # variation selectors supplement
    0x180B, 0x180C, 0x180D, 0x180F,  # Mongolian free variation selectors (category Mn)
    0x034F,  # combining grapheme joiner (category Mn, renders as nothing)
    0x17B4, 0x17B5,  # Khmer inherent vowels AQ/AA (category Mn, render as nothing)
    0x2800,  # Braille pattern blank (category So, looks like a space)
    0x1D159,  # musical symbol null notehead (category So, renders as nothing)
}
EMOJI_VS = 0xFE0F  # allowed only directly after a symbol (emoji presentation)
# Files without suffix that are binary on purpose (repo-relative POSIX paths). Empty on purpose: any other file
# without suffix (LICENSE, .gitignore, Makefile, ...) is text, so a NUL byte there is reported like in a .md file.
BINARY_WITHOUT_SUFFIX: set[str] = set()


def forbidden(ch: str, prev: str | None) -> bool:
    cp = ord(ch)
    if cp == EMOJI_VS:
        return prev is None or unicodedata.category(prev) not in ("So", "Sk", "Sm")
    return cp in FORBIDDEN_EXTRA or unicodedata.category(ch) == "Cf"


def _text_files():
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
        paths = [ROOT / p for p in out.decode("utf-8").split("\0") if p]
    except (OSError, subprocess.CalledProcessError):  # no git (e.g. sdist): fall back to the file tree
        paths = [p for p in ROOT.rglob("*") if not (SKIP_DIRS & set(p.relative_to(ROOT).parts))]
    for path in paths:
        if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES:
            yield path


def find_hidden(text: str) -> list[tuple[int, int]]:
    """Return (line, codepoint) for every forbidden character in ``text``.

    Lines are split on ``"\\n"`` only, so U+2028/U+2029/U+0085 are inspected instead of being taken as line breaks.
    """
    hits = []
    for line_no, line in enumerate(text.split("\n"), start=1):
        prev = None
        for ch in line:
            if forbidden(ch, prev):
                hits.append((line_no, ord(ch)))
            prev = ch
    return hits


def describe(line_no: int, cp: int) -> str:
    if cp == 0xFEFF and line_no == 1:
        return "U+FEFF at the start of the file: save it as UTF-8 without BOM"
    return f"U+{cp:04X} {unicodedata.name(chr(cp), 'unnamed')}"


def test_detector_finds_hidden_characters():
    assert find_hidden("plain text") == []
    assert find_hidden("a" + chr(0x200B) + "b") == [(1, 0x200B)]
    assert find_hidden("x\n" + chr(0x202E) + "evil") == [(2, 0x202E)]
    assert find_hidden("tag " + chr(0xE0041)) == [(1, 0xE0041)]
    assert find_hidden("alm" + chr(0x061C)) == [(1, 0x061C)]
    assert find_hidden("code" + chr(0x2028) + "comment") == [(1, 0x2028)]
    assert find_hidden("x\ny" + chr(0x0085)) == [(2, 0x0085)]
    assert find_hidden("text" + chr(0xFE01)) == [(1, 0xFE01)]
    assert find_hidden("text" + chr(0xE0100)) == [(1, 0xE0100)]
    assert find_hidden("A" + chr(0xFE0F)) == [(1, 0xFE0F)]
    assert find_hidden("mn" + chr(0x180B) + chr(0x180F)) == [(1, 0x180B), (1, 0x180F)]
    assert find_hidden("cgj" + chr(0x034F) + "khmer" + chr(0x17B4) + chr(0x17B5)) == [
        (1, 0x034F), (1, 0x17B4), (1, 0x17B5)]
    assert find_hidden("blank" + chr(0x2800) + "note" + chr(0x1D159)) == [(1, 0x2800), (1, 0x1D159)]


def test_emoji_presentation_selector_is_allowed():
    assert find_hidden(chr(0x2764) + chr(0xFE0F) + " heart") == []
    assert find_hidden("de " + chr(0x1F1E9) + chr(0x1F1EA)) == []


def test_bom_message_is_readable():
    assert "without BOM" in describe(1, 0xFEFF)
    assert describe(3, 0x200B).startswith("U+200B ZERO WIDTH SPACE")


def test_files_without_suffix_are_checked():
    names = {p.relative_to(ROOT).as_posix() for p in _text_files()}
    assert "LICENSE" in names


def scan_file(path: Path) -> list[str]:
    """Problems in one file. A NUL byte is itself a problem in every checked file, with or without suffix, and
    the text around it is still checked, so a NUL cannot hide what follows. Only paths in BINARY_WITHOUT_SUFFIX
    are skipped."""
    data = path.read_bytes()
    rel = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
    if path.suffix == "" and Path(rel).as_posix() in BINARY_WITHOUT_SUFFIX:
        return []
    problems = []
    if b"\0" in data:
        if path.suffix == "":
            problems.append(f"{rel}: NUL byte in a file without suffix (binary? see BINARY_WITHOUT_SUFFIX)")
        else:
            problems.append(f"{rel}: NUL byte in a text file")
    text = data.decode("utf-8", errors="replace")
    return problems + [f"{rel}:{line_no} {describe(line_no, cp)}" for line_no, cp in find_hidden(text)]


def test_nul_does_not_hide_text(tmp_path):
    f = tmp_path / "x.md"
    f.write_bytes(b"visible\x00" + chr(0x202E).encode("utf-8") + b"hidden")
    assert scan_file(f) == [f"{f}: NUL byte in a text file", f"{f}:1 U+202E RIGHT-TO-LEFT OVERRIDE"]


def test_nul_in_file_without_suffix_does_not_hide_text(tmp_path):
    g = tmp_path / "LICENSE"
    g.write_bytes(b"MIT\x00" + chr(0x200B).encode("utf-8") + b"hidden")
    problems = scan_file(g)
    assert problems[0].startswith(f"{g}: NUL byte in a file without suffix")
    assert problems[1:] == [f"{g}:1 U+200B ZERO WIDTH SPACE"]
    blob = tmp_path / "blob"
    blob.write_bytes(b"\x00\x01\x02")
    assert len(scan_file(blob)) == 1
    BINARY_WITHOUT_SUFFIX.add(blob.as_posix())
    try:
        assert scan_file(blob) == []
    finally:
        BINARY_WITHOUT_SUFFIX.discard(blob.as_posix())


def test_repository_has_no_hidden_characters():
    problems = []
    for path in _text_files():
        problems += scan_file(path)
    assert not problems, "Invisible or bidi characters found:\n" + "\n".join(problems[:50])
