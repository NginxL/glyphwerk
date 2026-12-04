import json

import pytest

from glyphwerk import l10n
from glyphwerk.cli import main
from glyphwerk.profile import GameProfile

PROFILE = GameProfile.from_dict({
    "schema_version": 1, "profile_id": "synthetic", "title": "Synthetic",
    "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2}, "tiny": {"max_line_px": 30, "max_lines": 1}},
})


def catalog(**target):
    entries = [
        {"id": "intro.01", "source": "Hello, {PLAYER}!", "target": "", "window": "msgbox_standard",
         "context": "First greeting"},
        {"id": "intro.02", "source": 'Say "hi"\\nto me.', "target": "", "window": "msgbox_standard", "max_bytes": 40},
        {"id": "menu.save", "source": "SAVE", "target": "", "window": "tiny"},
    ]
    for entry in entries:
        entry["target"] = target.get(entry["id"].replace(".", "_"), "")
    return {"schema_version": 1, "source_language": "en", "language": "de", "entries": entries}


def test_po_round_trip_keeps_escapes_and_ids():
    po = l10n.export_po(catalog())
    assert 'msgctxt "intro.02"' in po and r'msgid "Say \"hi\"\\nto me."' in po
    assert "#. window: msgbox_standard" in po and "Language: de" in po
    translated = po.replace('msgid "Hello, {PLAYER}!"\nmsgstr ""', 'msgid "Hello, {PLAYER}!"\nmsgstr "Hallo, {PLAYER}!"')
    translated = translated.replace(r'msgid "Say \"hi\"\\nto me."' + '\nmsgstr ""',
                                    r'msgid "Say \"hi\"\\nto me."' + '\nmsgstr "Sag \\"hi\\"\\\\nzu mir."')
    merged, findings = l10n.import_po(catalog(), translated)
    assert findings == []
    by_id = {e["id"]: e["target"] for e in merged["entries"]}
    assert by_id == {"intro.01": "Hallo, {PLAYER}!", "intro.02": 'Sag "hi"\\nzu mir.', "menu.save": ""}
    assert l10n.coverage(merged) == {"total": 3, "translated": 2, "percent": 66.67}


def test_import_rejects_source_drift_unknown_ids_and_fuzzy():
    po = "\n".join([
        'msgctxt "intro.01"', 'msgid "Hello!"', 'msgstr "Hallo!"', "",
        'msgctxt "ghost"', 'msgid "x"', 'msgstr "y"', "",
        "#, fuzzy", 'msgctxt "menu.save"', 'msgid "SAVE"', 'msgstr "SICHERN"', "",
    ])
    merged, findings = l10n.import_po(catalog(), po)
    assert sorted((f.id, f.code) for f in findings) == [
        ("ghost", "unknown-id"), ("intro.01", "source-changed"), ("menu.save", "fuzzy")]
    assert all(e["target"] == "" for e in merged["entries"])
    merged, _ = l10n.import_po(catalog(), po, keep_fuzzy=True)
    assert merged["entries"][2]["target"] == "SICHERN"


def test_parse_po_multiline_and_errors():
    po = 'msgid ""\nmsgstr ""\n"Language: de\\n"\n\nmsgctxt "a"\nmsgid ""\n"Hel"\n"lo"\nmsgstr "Hal"\n"lo"\n'
    assert l10n.parse_po(po) == {"a": ("Hello", "Hallo", False)}
    with pytest.raises(ValueError, match="msgctxt"):
        l10n.parse_po('msgid "x"\nmsgstr "y"\n')
    with pytest.raises(ValueError, match="plural"):
        l10n.parse_po('msgctxt "a"\nmsgid "x"\nmsgid_plural "xs"\nmsgstr[0] "y"\n')
    with pytest.raises(ValueError, match="escape"):
        l10n.parse_po('msgctxt "a"\nmsgid "\\x"\nmsgstr ""\n')


def test_checks_find_each_rule_and_pass_good_text():
    good = catalog(intro_01="Hallo, {PLAYER}!", intro_02="Sag hi\\nzu mir.", menu_save="OK")
    assert l10n.check_catalog(good, PROFILE) == []
    bad = catalog(intro_01="Hallo!", intro_02="Ein sehr langer Satz, der niemals in dieses Fenster passt\\nzwei\\ndrei",
                  menu_save="SPEICHERN✓")
    codes = sorted((f.id, f.code) for f in l10n.check_catalog(bad, PROFILE))
    assert ("intro.01", "control-codes") in codes
    assert ("intro.02", "line-too-wide") in codes and ("intro.02", "too-many-lines") in codes
    assert ("intro.02", "byte-budget") in codes
    assert ("menu.save", "unencodable") in codes and ("menu.save", "line-too-wide") in codes


def test_page_breaks_reset_line_count_and_untranslated_is_warning():
    paged = catalog(intro_01="Hallo, {PLAYER}!\\nZeile zwei\\pSeite zwei\\nnoch eine")
    findings = l10n.check_catalog(paged, PROFILE)
    assert [f.code for f in findings if f.id == "intro.01"] == []
    assert {f.severity for f in findings} == {"warning"}


def test_catalog_validation():
    with pytest.raises(ValueError, match="Duplicate"):
        l10n.validate_catalog({"schema_version": 1, "entries": [{"id": "a", "source": "x"}, {"id": "a", "source": "y"}]})
    with pytest.raises(ValueError, match="id"):
        l10n.validate_catalog({"schema_version": 1, "entries": [{"id": "a b", "source": "x"}]})


def test_cli_export_import_check(tmp_path, capsys):
    cat = tmp_path / "de.json"
    cat.write_text(json.dumps(catalog()), encoding="utf-8")
    prof = tmp_path / "p.json"
    prof.write_text(json.dumps({"schema_version": 1, "profile_id": "s", "title": "S",
                                "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2},
                                            "tiny": {"max_line_px": 30, "max_lines": 1}}}), encoding="utf-8")
    po = tmp_path / "de.po"
    assert main(["l10n", "export", "--catalog", str(cat), "--out", str(po)]) == 0
    po.write_text(po.read_text(encoding="utf-8").replace('msgid "SAVE"\nmsgstr ""', 'msgid "SAVE"\nmsgstr "SPEICHERN"'),
                  encoding="utf-8")
    merged = tmp_path / "merged.json"
    assert main(["l10n", "import", "--catalog", str(cat), "--po", str(po), "--out", str(merged)]) == 0
    capsys.readouterr()
    assert main(["l10n", "check", "--catalog", str(merged), "--profile", str(prof), "--format", "github"]) == 1
    out = capsys.readouterr().out
    assert "::error" in out and "menu.save: Page 1 line 1" in out and "::warning" in out
    with pytest.raises(SystemExit):
        main(["l10n", "check", "--catalog", str(cat)])


def test_xliff_round_trip_states_and_guards():
    xlf = l10n.export_xliff(catalog(intro_01="Hallo, {PLAYER}!"))
    assert 'version="2.0"' in xlf and 'srcLang="en"' in xlf and 'trgLang="de"' in xlf
    assert 'name="intro.02"' in xlf and 'category="window"' in xlf and 'state="initial"' in xlf
    units = l10n.parse_xliff(xlf)
    assert units["intro.01"] == ("Hello, {PLAYER}!", "Hallo, {PLAYER}!", False)
    assert units["intro.02"] == ('Say "hi"\\nto me.', "", True)
    done = xlf.replace("<target>Hallo, {PLAYER}!</target>", "<target>Servus, {PLAYER}!</target>")
    merged, findings = l10n.import_xliff(catalog(), done)
    assert findings == [] and merged["entries"][0]["target"] == "Servus, {PLAYER}!"
    unconfirmed = xlf.replace('<segment state="initial">\n        <source>SAVE</source>',
                              '<segment state="initial">\n        <source>SAVE</source>\n        <target>OK</target>')
    _, findings = l10n.import_xliff(catalog(), unconfirmed)
    assert [(f.id, f.code) for f in findings] == [("menu.save", "fuzzy")]
    with pytest.raises(ValueError, match="DOCTYPE"):
        l10n.parse_xliff('<!DOCTYPE x [<!ENTITY a "b">]>' + xlf.split("\n", 1)[1])
    with pytest.raises(ValueError, match="inline"):
        l10n.parse_xliff(xlf.replace("<source>SAVE</source>", '<source>SA<ph id="1"/>VE</source>'))
    with pytest.raises(ValueError, match="XLIFF 2.0"):
        l10n.parse_xliff('<xliff version="1.2"/>')


def test_cli_xliff_by_extension(tmp_path):
    cat = tmp_path / "de.json"
    cat.write_text(json.dumps(catalog(intro_01="Hallo, {PLAYER}!")), encoding="utf-8")
    xlf = tmp_path / "de.xlf"
    assert main(["l10n", "export", "--catalog", str(cat), "--out", str(xlf)]) == 0
    assert xlf.read_text(encoding="utf-8").startswith('<?xml version="1.0" encoding="UTF-8"?>')
    out = tmp_path / "merged.json"
    assert main(["l10n", "import", "--catalog", str(cat), "--in", str(xlf), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["entries"][0]["target"] == "Hallo, {PLAYER}!"
