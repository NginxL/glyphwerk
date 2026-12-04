import pytest

from glyphwerk import l10n
from glyphwerk.profile import GameProfile

PROFILE = GameProfile.from_dict({"schema_version": 1, "profile_id": "s", "title": "S",
                                 "windows": {"move_name": {"max_line_px": 72, "max_lines": 1}}})
TERMS = [{"source": "Glare", "target": "Schlangenblick", "kind": "move"}]


@pytest.mark.parametrize(("display", "full", "ok"), [
    ("Schlangenbl.", "Schlangenblick", True),
    ("Unheils-Kl.", "Unheilsklauen", True),
    ("Fähigkeitst.", "Fähigkeitstausch", True),
    ("Giftblick", "Schlangenblick", False),
    ("Kl.", "Unheilsklauen", False),
    ("", "Trank", False),
])
def test_short_form_rule(display, full, ok):
    assert l10n.is_short_form(display, full) is ok


def entry(**extra):
    return {"id": "move.137", "source": "Glare", "target": "Schlangenblick", "window": "move_name", "max_bytes": 13,
            **extra}


def catalog(*entries):
    return {"schema_version": 1, "language": "de", "entries": list(entries)}


def test_full_name_too_long_without_display():
    codes = {f.code for f in l10n.check_catalog(catalog(entry()), PROFILE, glossary=TERMS)}
    assert codes == {"byte-budget", "line-too-wide"}


def test_display_form_fits_and_keeps_canon():
    findings = l10n.check_catalog(catalog(entry(display="Schlangenbl.")), PROFILE, glossary=TERMS)
    assert findings == []


def test_unrelated_display_is_flagged_but_canon_still_checked():
    findings = l10n.check_catalog(catalog(entry(display="Giftblick")), PROFILE, glossary=TERMS)
    assert [(f.code, f.severity) for f in findings] == [("display-form", "warning")]
    wrong_canon = l10n.check_catalog(catalog(entry(target="Giftblick")), PROFILE, glossary=TERMS)
    assert "glossary" in {f.code for f in wrong_canon}


def test_display_in_po_comment_and_validation():
    assert "#. shown in game as: Schlangenbl." in l10n.export_po(catalog(entry(display="Schlangenbl.")))
    with pytest.raises(ValueError, match="display"):
        l10n.validate_catalog(catalog(entry(display=7)))
