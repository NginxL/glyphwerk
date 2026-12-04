"""Routing over several providers, accounts and instances (issue #52)."""
import json
import sys
import threading
import time

import pytest

from glyphwerk import ai
from glyphwerk.cli import main
from glyphwerk.profile import GameProfile

PROFILE = GameProfile.from_dict({"schema_version": 1, "profile_id": "s", "title": "S",
                                 "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2}}})

ECHO = '''
import json, sys
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
text = sys.stdin.read()
items = json.loads(text[text.index("\\n\\n[") + 2:])
print(json.dumps([{"id": i["id"], "target": "DE " + i["source"]} for i in items]))
'''


def catalog(n):
    return {"schema_version": 1, "source_language": "en", "language": "de",
            "entries": [{"id": f"e{i}", "source": f"Line {i}", "target": "", "window": "msgbox_standard"}
                        for i in range(n)]}


@pytest.fixture
def echo(tmp_path):
    script = tmp_path / "echo_cli.py"
    script.write_text(ECHO, encoding="utf-8")
    return {"kind": "cli", "command": [sys.executable, str(script)], "model": "m"}


@pytest.fixture
def quota(tmp_path):
    path = tmp_path / "quota.json"

    def write(**used):
        path.write_text(json.dumps({"accounts": [{"key": k, "week": {"used": v}, "five": {"used": 0}}
                                                 for k, v in used.items()]}), encoding="utf-8")
        return str(path)
    return write


BROKEN = {"kind": "cli", "command": [sys.executable, "-c", "import sys; sys.exit(3)"]}


def test_failover_to_next_provider_and_circuit_breaker(echo):
    config = {"providers": {"broken": BROKEN, "ok": echo}, "roles": {"translate": ["broken", "ok"]}}
    result = ai.suggest(catalog(3), PROFILE, config, batch_size=1)
    assert result.accepted == ["e0", "e1", "e2"] and set(result.provenance.values()) == {"ok"}
    assert result.usage["broken"]["failures"] == 2 and "2 failures in a row" in result.usage["broken"]["skipped"]
    assert result.usage["ok"]["calls"] == 3 and result.calls == 5


def test_every_provider_failing_names_the_last_error():
    def caller(spec, prompt, *, system):
        raise RuntimeError(f"{spec['model']} is down")

    config = {"providers": {"a": {"kind": "openai", "model": "a"}, "b": {"kind": "openai", "model": "b"}},
              "roles": {"translate": ["a", "b"]}}
    router = ai.Router(config, "translate", ai.Budget(), caller=caller)
    with pytest.raises(ai.NoProviderAvailable, match=r"^No provider available: a: failed: a is down; b: failed: b is down$"):
        router.call("s", "p")
    assert router.usage["a"]["failures"] == 1 and router.usage["b"]["failures"] == 1


def test_quota_aware_routing_skips_exhausted_subscription(echo, quota):
    config = {"providers": {"sub-a": {**echo, "quota_account": "acc-a"}, "sub-b": {**echo, "quota_account": "acc-b"}},
              "roles": {"translate": ["sub-a", "sub-b"]}}
    budget = ai.Budget(quota_file=quota(**{"acc-a": 96.0, "acc-b": 20.0}), stop_at_week_percent=90)
    result = ai.suggest(catalog(2), PROFILE, config, batch_size=1, budget=budget)
    assert set(result.provenance.values()) == {"sub-b"}
    assert result.usage["sub-a"]["skipped"] == "acc-a: week quota at 96.0% (stop at 90%)"
    config["providers"]["sub-a"]["stop_at_week_percent"] = 99
    budget = ai.Budget(quota_file=budget.quota_file, stop_at_week_percent=90)
    assert set(ai.suggest(catalog(1), PROFILE, config, budget=budget).provenance.values()) == {"sub-a"}


def test_own_max_calls_then_next_provider(echo):
    config = {"providers": {"cheap": {**echo, "max_calls": 1}, "rest": echo}, "roles": {"translate": ["cheap", "rest"]}}
    result = ai.suggest(catalog(3), PROFILE, config, batch_size=1)
    assert result.provenance == {"e0": "cheap", "e1": "rest", "e2": "rest"}
    assert result.usage["cheap"]["skipped"] == "own max_calls 1 reached"


def test_no_provider_available_names_every_reason(echo, quota, tmp_path):
    config = {"providers": {"a": {**echo, "quota_account": "a"}, "b": {**echo, "quota_account": "b"}},
              "roles": {"translate": ["a", "b"]}}
    path = quota(a=95.0, b=99.0)
    with pytest.raises(ai.NoProviderAvailable, match=r"a: week quota at 95.0%.*b: week quota at 99.0%"):
        ai.suggest(catalog(1), PROFILE, config, budget=ai.Budget(quota_file=path, stop_at_week_percent=90))
    cfg = tmp_path / "ai.json"
    cfg.write_text(json.dumps({**config, "budget": {"quota_file": path, "stop_at_week_percent": 90}}), encoding="utf-8")
    cat = tmp_path / "cat.json"
    cat.write_text(json.dumps(catalog(1)), encoding="utf-8")
    prof = tmp_path / "p.json"
    prof.write_text(json.dumps({"schema_version": 1, "profile_id": "s", "title": "S",
                                "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2}}}), encoding="utf-8")
    assert main(["ai", "suggest", "--config", str(cfg), "--catalog", str(cat), "--profile", str(prof),
                 "--out", str(tmp_path / "o.json")]) == 3


def test_parallel_instances_are_respected_and_spread():
    active, peak, lock = {"x": 0, "y": 0}, {"x": 0, "y": 0}, threading.Lock()

    def caller(spec, prompt, *, system):
        name = spec["model"]
        with lock:
            active[name] += 1
            peak[name] = max(peak[name], active[name])
        time.sleep(0.05)
        with lock:
            active[name] -= 1
        return "[]"

    config = {"providers": {"x": {"kind": "openai", "model": "x", "instances": 2},
                            "y": {"kind": "openai", "model": "y", "instances": 1}},
              "roles": {"translate": ["x", "y"]}, "routing": {"strategy": "spread"}}
    router = ai.Router(config, "translate", ai.Budget(), caller=caller)
    threads = [threading.Thread(target=router.call, args=("s", "p")) for _ in range(9)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak["x"] <= 2 and peak["y"] == 1
    assert router.usage["x"]["calls"] + router.usage["y"]["calls"] == 9 and router.usage["y"]["calls"] >= 2


def test_suggest_parallel_keeps_order(echo):
    config = {"providers": {"a": {**echo, "instances": 2}, "b": echo}, "roles": {"translate": ["a", "b"]}}
    result = ai.suggest(catalog(6), PROFILE, config, batch_size=1, parallel=3)
    assert result.accepted == [f"e{i}" for i in range(6)] and result.calls == 6
    assert {e["target"] for e in result.catalog["entries"]} == {f"DE Line {i}" for i in range(6)}


def test_routing_config_validation_and_status(echo, quota):
    with pytest.raises(ValueError, match="unknown provider"):
        ai.validate_config({"providers": {"a": echo}, "roles": {"translate": ["a", "z"]}})
    with pytest.raises(ValueError, match="instances"):
        ai.validate_config({"providers": {"a": {**echo, "instances": 0}}})
    with pytest.raises(ValueError, match="strategy"):
        ai.validate_config({"providers": {"a": echo}, "routing": {"strategy": "random"}})
    config = {"providers": {"a": {**echo, "quota_account": "a", "max_calls": 5}}}
    rows = ai.provider_status(config, ai.Budget(quota_file=quota(a=97.0), stop_at_week_percent=90))
    assert rows[0]["quota_stop"].startswith("a: week quota at 97.0%") and rows[0]["max_calls"] == 5
