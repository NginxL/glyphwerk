"""AI drafts for translation catalogs, with the user's own subscription or API.

Every team picks its own providers and models in a small JSON config::

    {
      "providers": {
        "claude-sub": {"kind": "cli", "command": ["claude", "-p", "--model", "{model}"], "model": "sonnet"},
        "codex-sub":  {"kind": "cli", "command": ["codex", "exec", "--model", "{model}", "-"], "model": "gpt-5.5"},
        "anthropic":  {"kind": "anthropic", "model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY"},
        "local":      {"kind": "openai", "base_url": "http://localhost:11434/v1", "model": "llama3"}
      },
      "roles": {"translate": "claude-sub"},
      "budget": {"max_calls": 50, "max_prompt_chars": 300000,
                 "quota_file": "quota.json", "quota_account": "team-main", "stop_at_week_percent": 90}
    }

``cli`` providers run a command the user already has installed and logged in
(a subscription such as Claude Code, Codex CLI or Gemini CLI); the prompt goes to
stdin and the answer is read from stdout. Glyphwerk never stores credentials:
API providers read their key from the named environment variable.

Every suggestion passes ``l10n.check_entry`` (encoding, control codes, window
width, byte budget, glossary). Failing drafts are retried once with the findings;
drafts that still fail are not written. Accepted drafts are marked
``"review": "ai"`` so PO export flags them as fuzzy until a human confirms them.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from glyphwerk import l10n
from glyphwerk.codec.width import FontWidths
from glyphwerk.glossary import TermBase
from glyphwerk.profile import GameProfile

PROVIDER_KINDS = {"cli", "anthropic", "openai"}


class BudgetExceeded(RuntimeError):
    pass


def load_config(path: str | Path) -> dict:
    return validate_config(json.loads(Path(path).read_text(encoding="utf-8")))


def validate_config(config: dict) -> dict:
    providers = config.get("providers")
    if not isinstance(providers, dict) or not providers:
        raise ValueError("AI config needs a providers object")
    for name, spec in providers.items():
        kind = spec.get("kind")
        if kind not in PROVIDER_KINDS:
            raise ValueError(f"Provider {name}: kind must be one of {sorted(PROVIDER_KINDS)}")
        if kind == "cli":
            command = spec.get("command")
            if not isinstance(command, list) or not command or not all(isinstance(p, str) for p in command):
                raise ValueError(f"Provider {name}: command must be a list of strings (no shell)")
        elif not isinstance(spec.get("model"), str):
            raise ValueError(f"Provider {name}: model is required")
    for role, name in config.get("roles", {}).items():
        if name not in providers:
            raise ValueError(f"Role {role} uses unknown provider {name}")
    return config


def provider_status(config: dict) -> list[dict]:
    """Which providers are usable on this machine (command installed or key present)."""
    rows = []
    for name, spec in validate_config(config)["providers"].items():
        if spec["kind"] == "cli":
            ready = shutil.which(spec["command"][0]) is not None
            detail = spec["command"][0]
        else:
            env = spec.get("api_key_env") or ("ANTHROPIC_API_KEY" if spec["kind"] == "anthropic" else "")
            ready = not env or bool(os.environ.get(env))
            detail = f"key from ${env}" if env else "no key needed"
        rows.append({"provider": name, "kind": spec["kind"], "model": spec.get("model"), "ready": ready,
                     "detail": detail})
    return rows


@dataclass
class Budget:
    max_calls: int | None = None
    max_prompt_chars: int | None = None
    quota_file: str | None = None
    quota_account: str | None = None
    stop_at_week_percent: float | None = None
    stop_at_five_percent: float | None = None
    calls: int = 0
    prompt_chars: int = 0
    log: list[str] = field(default_factory=list)

    @classmethod
    def from_config(cls, config: dict, base: Path) -> Budget:
        raw = dict(config.get("budget", {}))
        if raw.get("quota_file"):
            raw["quota_file"] = str((base / raw["quota_file"]).resolve())
        return cls(**{k: raw[k] for k in ("max_calls", "max_prompt_chars", "quota_file", "quota_account",
                                          "stop_at_week_percent", "stop_at_five_percent") if k in raw})

    def check(self, prompt: str) -> None:
        if self.max_calls is not None and self.calls + 1 > self.max_calls:
            raise BudgetExceeded(f"max_calls {self.max_calls} reached")
        if self.max_prompt_chars is not None and self.prompt_chars + len(prompt) > self.max_prompt_chars:
            raise BudgetExceeded(f"max_prompt_chars {self.max_prompt_chars} would be exceeded")
        if self.quota_file and self.quota_account:
            self._check_quota()
        self.calls += 1
        self.prompt_chars += len(prompt)

    def _check_quota(self) -> None:
        data = json.loads(Path(self.quota_file).read_text(encoding="utf-8"))
        account = next((a for a in data.get("accounts", []) if a.get("key") == self.quota_account), None)
        if account is None:
            raise BudgetExceeded(f"Quota account {self.quota_account!r} not found")
        for window, limit in (("week", self.stop_at_week_percent), ("five", self.stop_at_five_percent)):
            used = (account.get(window) or {}).get("used")
            if limit is not None and isinstance(used, (int, float)) and used >= limit:
                raise BudgetExceeded(f"{self.quota_account}: {window} quota at {used}% (stop at {limit}%)")


def call_provider(spec: dict, prompt: str, *, system: str, timeout: int = 300) -> str:
    kind, model = spec["kind"], spec.get("model", "")
    if kind == "cli":
        command = [part.replace("{model}", model) for part in spec["command"]]
        result = subprocess.run(command, input=system + "\n\n" + prompt, capture_output=True, text=True,
                                encoding="utf-8", timeout=timeout, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"{command[0]} exited with {result.returncode}: {result.stderr.strip()[:300]}")
        return result.stdout
    if kind == "anthropic":
        key = os.environ.get(spec.get("api_key_env", "ANTHROPIC_API_KEY"), "")
        body = {"model": model, "max_tokens": spec.get("max_tokens", 4096), "system": system,
                "messages": [{"role": "user", "content": prompt}]}
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        url = spec.get("base_url", "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        data = _post(url, body, headers, timeout)
        return "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text")
    key = os.environ.get(spec.get("api_key_env", ""), "") if spec.get("api_key_env") else ""
    body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    headers = {"content-type": "application/json", **({"authorization": f"Bearer {key}"} if key else {})}
    data = _post(spec.get("base_url", "https://api.openai.com/v1").rstrip("/") + "/chat/completions", body, headers,
                 timeout)
    return data["choices"][0]["message"]["content"]


def _post(url: str, body: dict, headers: dict, timeout: int) -> dict:
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL comes from the user config
        return json.loads(response.read().decode("utf-8"))


def parse_answer(text: str) -> dict[str, str]:
    """Extract ``[{"id": ..., "target": ...}]`` from a model answer (code fences and prose are ignored)."""
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("Answer contains no JSON list")
    rows = json.loads(text[start:end + 1])
    return {row["id"]: row["target"] for row in rows
            if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("target"), str)}


def build_prompt(batch: list[dict], catalog: dict, profile: GameProfile, termbase: TermBase | None,
                 feedback: dict[str, list[str]] | None = None) -> tuple[str, str]:
    language = catalog.get("language", "the target language")
    system = (
        f"You translate video game text from {catalog.get('source_language', 'en')} into {language}. "
        "Keep every control code exactly: {PLAYER}, {BUFFER1}, [#..] and other brace or bracket codes. "
        "\\n starts a new line, \\l scrolls, \\p starts a new page; you may move line breaks to fit the window. "
        "Write natural, idiomatic dialogue, not a literal gloss. Use official terms where given. "
        'Answer with a JSON list only: [{"id": "...", "target": "..."}].'
    )
    items = []
    for entry in batch:
        item = {"id": entry["id"], "source": entry["source"]}
        window = profile.windows.get(entry.get("window", ""))
        if window:
            item["limit"] = f"{window.max_lines} lines per page, {window.max_line_px} px per line"
        if entry.get("max_bytes"):
            item["max_bytes"] = entry["max_bytes"]
        if entry.get("context"):
            item["context"] = entry["context"]
        if termbase is not None:
            terms = termbase.required_terms(entry["source"], entry.get("category"))
            if terms:
                item["required_terms"] = terms
        if feedback and entry["id"] in feedback:
            item["previous_attempt_failed"] = feedback[entry["id"]]
        items.append(item)
    return system, json.dumps(items, ensure_ascii=False, indent=1)


@dataclass
class SuggestResult:
    catalog: dict
    accepted: list[str]
    rejected: dict[str, list[str]]
    calls: int
    prompt_chars: int
    planned_batches: int


def suggest(catalog: dict, profile: GameProfile, config: dict, *, role: str = "translate",
            glossary: list[dict] | None = None, ids: list[str] | None = None, limit: int | None = None,
            batch_size: int = 20, dry_run: bool = False, budget: Budget | None = None,
            fonts: FontWidths | None = None) -> SuggestResult:
    l10n.validate_catalog(catalog)
    validate_config(config)
    provider = config["providers"][config.get("roles", {}).get(role) or next(iter(config["providers"]))]
    budget = budget or Budget()
    termbase = TermBase(glossary) if glossary else None
    base = fonts or FontWidths.load()
    fonts = FontWidths(base.width_by_byte, profile.buffer_max_px)
    merged = json.loads(json.dumps(catalog))
    wanted = set(ids) if ids else None
    todo = [e for e in merged["entries"] if (e["id"] in wanted if wanted else not e.get("target"))][:limit]
    batches = [todo[i:i + batch_size] for i in range(0, len(todo), batch_size)]
    accepted, rejected = [], {}
    if dry_run:
        chars = sum(len("".join(build_prompt(b, merged, profile, termbase))) for b in batches)
        return SuggestResult(merged, [], {}, 0, chars, len(batches))
    for batch in batches:
        feedback: dict[str, list[str]] = {}
        pending = batch
        for _attempt in range(2):
            system, prompt = build_prompt(pending, merged, profile, termbase, feedback)
            budget.check(system + prompt)
            answers = parse_answer(call_provider(provider, prompt, system=system))
            retry = []
            for entry in pending:
                draft = answers.get(entry["id"])
                if draft is None:
                    feedback[entry["id"]] = ["missing in answer"]
                    retry.append(entry)
                    continue
                findings = [f for f in l10n.check_entry({**entry, "target": draft}, profile, fonts, termbase)
                            if f.severity == "error"]
                if findings:
                    feedback[entry["id"]] = [f"{f.code}: {f.message}" for f in findings]
                    retry.append(entry)
                else:
                    entry["target"], entry["review"] = draft, "ai"
                    accepted.append(entry["id"])
                    feedback.pop(entry["id"], None)
            pending = retry
            if not pending:
                break
        rejected.update({entry["id"]: feedback.get(entry["id"], []) for entry in pending})
    return SuggestResult(merged, accepted, rejected, budget.calls, budget.prompt_chars, len(batches))
