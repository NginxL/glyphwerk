import io
import json
import sys

import pytest

from glyphwerk import ai, l10n
from glyphwerk.cli import main
from glyphwerk.profile import GameProfile

PROFILE = GameProfile.from_dict({"schema_version": 1, "profile_id": "s", "title": "S",
                                 "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2}}})
TERMS = [{"source": "Glare", "target": "Schlangenblick", "kind": "move"}]

FAKE_CLI = '''
import json, sys
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
text = sys.stdin.read()
items = json.loads(text[text.index("\\n\\n[") + 2:])
with open(sys.argv[1], "a", encoding="utf-8") as log:
    log.write(json.dumps(items) + "\\n")
answers = {"Hello, {PLAYER}!": "Hallo, {PLAYER}!", "Use Glare!": "Nutze Schlangenblick!", "FIX me": "Repariert"}
out = []
for item in items:
    source = item["source"]
    if source.startswith("BAD") or (source == "FIX me" and "previous_attempt_failed" not in item):
        target = "viel zu lang " * 20
    else:
        target = answers.get(source, "DE " + source)
    out.append({"id": item["id"], "target": target})
print("Here you go:\\n```json\\n" + json.dumps(out) + "\\n```")
'''


def catalog(*sources):
    return {"schema_version": 1, "source_language": "en", "language": "de",
            "entries": [{"id": f"e{i}", "source": s, "target": "", "window": "msgbox_standard"}
                        for i, s in enumerate(sources)]}


@pytest.fixture
def fake(tmp_path):
    script = tmp_path / "fake_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    log = tmp_path / "calls.log"
    config = {"providers": {"sub": {"kind": "cli", "command": [sys.executable, str(script), str(log)],
                                    "model": "m"}}, "roles": {"translate": "sub"}}
    return config, log


def test_suggest_accepts_checked_drafts_retries_once_and_marks_review(fake):
    config, log = fake
    result = ai.suggest(catalog("Hello, {PLAYER}!", "Use Glare!", "FIX me"), PROFILE, config, glossary=TERMS)
    assert result.accepted == ["e0", "e1", "e2"] and result.rejected == {} and result.calls == 2
    entries = {e["id"]: e for e in result.catalog["entries"]}
    assert entries["e1"]["target"] == "Nutze Schlangenblick!" and entries["e1"]["review"] == "ai"
    first, second = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert first[1]["required_terms"] == ["Glare → Schlangenblick"]
    assert [item["id"] for item in second] == ["e2"] and "line-too-wide" in second[0]["previous_attempt_failed"][0]
    po = l10n.export_po(result.catalog)
    assert po.count("#, fuzzy") == 3
    confirmed = po.replace('#, fuzzy\nmsgctxt "e0"', 'msgctxt "e0"')
    merged, findings = l10n.import_po(result.catalog, confirmed)
    assert "review" not in merged["entries"][0] and merged["entries"][1]["review"] == "ai"
    assert {f.code for f in findings} == {"fuzzy"}


def test_drafts_that_keep_failing_are_not_written(fake):
    config, _ = fake
    result = ai.suggest(catalog("BAD one", "Hello, {PLAYER}!"), PROFILE, config)
    assert result.accepted == ["e1"] and list(result.rejected) == ["e0"]
    assert result.catalog["entries"][0]["target"] == "" and "line-too-wide" in result.rejected["e0"][0]


def test_budget_limits_and_quota_threshold(fake, tmp_path):
    config, log = fake
    with pytest.raises(ai.BudgetExceeded, match="max_calls"):
        ai.suggest(catalog("FIX me"), PROFILE, config, budget=ai.Budget(max_calls=1))
    quota = tmp_path / "quota.json"
    quota.write_text(json.dumps({"accounts": [{"key": "team", "week": {"used": 95.0}, "five": {"used": 10.0}}]}),
                     encoding="utf-8")
    log.unlink(missing_ok=True)
    with pytest.raises(ai.BudgetExceeded, match="week quota at 95.0%"):
        ai.suggest(catalog("Hello, {PLAYER}!"), PROFILE, config,
                   budget=ai.Budget(quota_file=str(quota), quota_account="team", stop_at_week_percent=90))
    assert not log.exists()


def test_dry_run_plans_without_calls(fake):
    config, log = fake
    result = ai.suggest(catalog(*[f"Line {i}" for i in range(5)]), PROFILE, config, batch_size=2, dry_run=True)
    assert result.planned_batches == 3 and result.calls == 0 and result.prompt_chars > 0 and not log.exists()


def test_config_validation_and_provider_status(monkeypatch):
    with pytest.raises(ValueError, match="kind"):
        ai.validate_config({"providers": {"x": {"kind": "magic", "model": "m"}}})
    with pytest.raises(ValueError, match="no shell"):
        ai.validate_config({"providers": {"x": {"kind": "cli", "command": "claude -p"}}})
    with pytest.raises(ValueError, match="unknown provider"):
        ai.validate_config({"providers": {"x": {"kind": "openai", "model": "m"}}, "roles": {"translate": "y"}})
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    rows = ai.provider_status({"providers": {
        "missing-cli": {"kind": "cli", "command": ["glyphwerk-no-such-cli-xyz"]},
        "api": {"kind": "anthropic", "model": "claude-sonnet-5-5"},
        "local": {"kind": "openai", "model": "llama3", "base_url": "http://localhost:11434/v1"}}})
    assert [(r["provider"], r["ready"]) for r in rows] == [("missing-cli", False), ("api", False), ("local", True)]


def test_anthropic_request_shape(monkeypatch):
    seen = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout):
        seen.update(url=request.full_url, headers=dict(request.header_items()), body=json.loads(request.data))
        return Response(json.dumps({"content": [{"type": "text", "text": '[{"id": "e0", "target": "Hallo"}]'}]})
                        .encode("utf-8"))

    monkeypatch.setattr(ai.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("MY_KEY", "test-key-not-real")
    spec = {"kind": "anthropic", "model": "claude-sonnet-5-5", "api_key_env": "MY_KEY"}
    assert ai.parse_answer(ai.call_provider(spec, "[]", system="rules")) == {"e0": "Hallo"}
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["body"]["model"] == "claude-sonnet-5-5" and seen["body"]["system"] == "rules"
    assert seen["headers"]["X-api-key"] == "test-key-not-real"


def test_cli_providers_and_dry_run(fake, tmp_path, capsys):
    config, _ = fake
    cfg = tmp_path / "ai.json"
    cfg.write_text(json.dumps(config), encoding="utf-8")
    cat = tmp_path / "cat.json"
    cat.write_text(json.dumps(catalog("Hello, {PLAYER}!")), encoding="utf-8")
    prof = tmp_path / "p.json"
    prof.write_text(json.dumps({"schema_version": 1, "profile_id": "s", "title": "S",
                                "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2}}}), encoding="utf-8")
    assert main(["ai", "providers", "--config", str(cfg)]) == 0
    assert json.loads(capsys.readouterr().out)["providers"][0]["ready"] is True
    assert main(["ai", "suggest", "--config", str(cfg), "--catalog", str(cat), "--profile", str(prof), "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["batches"] == 1
    out = tmp_path / "out.json"
    assert main(["ai", "suggest", "--config", str(cfg), "--catalog", str(cat), "--profile", str(prof),
                 "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["entries"][0]["review"] == "ai"
    with pytest.raises(SystemExit):
        main(["ai", "suggest", "--config", str(cfg), "--catalog", str(cat)])
