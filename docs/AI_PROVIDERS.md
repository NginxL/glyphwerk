# AI drafts with your own subscription or API

`glyphwerk ai` writes first drafts for untranslated catalog entries. Your team chooses the provider and the model. Glyphwerk checks every draft against the game before it reaches a human.

- **Subscription:** use the command-line tool you already pay for and are logged in to (Claude Code, Codex CLI, Gemini CLI, or any tool that reads a prompt on stdin and prints the answer). No API key needed.
- **API:** Anthropic Messages API or any OpenAI-compatible endpoint (including local servers such as Ollama or LM Studio). The key is read from an environment variable that you name; Glyphwerk never stores it.

## Config

Copy [`examples/ai/glyphwerk-ai.example.json`](../examples/ai/glyphwerk-ai.example.json) and keep only what you use:

```json
{
  "providers": {
    "claude-sub": {"kind": "cli", "command": ["claude", "-p", "--model", "{model}"], "model": "sonnet"},
    "codex-sub":  {"kind": "cli", "command": ["codex", "exec", "--model", "{model}", "-"], "model": "gpt-5.5"},
    "anthropic":  {"kind": "anthropic", "model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY"},
    "local":      {"kind": "openai", "base_url": "http://localhost:11434/v1", "model": "llama3"}
  },
  "roles": {"translate": "claude-sub", "review": "codex-sub"},
  "budget": {"max_calls": 50, "max_prompt_chars": 300000,
             "quota_file": "quota.json", "quota_account": "team-main",
             "stop_at_week_percent": 90, "stop_at_five_percent": 95}
}
```

| Field | Meaning |
| --- | --- |
| `providers.*.kind` | `cli`, `anthropic` or `openai` (OpenAI-compatible). |
| `providers.*.command` | For `cli`: the command as a list (no shell). `{model}` is replaced by `model`. The prompt arrives on stdin as UTF-8. |
| `roles` | Which provider each task uses. Every team member can keep a personal config with their own models. |
| `budget.max_calls`, `budget.max_prompt_chars` | Hard stop for one run. |
| `budget.quota_file` + `quota_account` | A JSON file with your plan usage, for example exported by a quota dashboard: `{"accounts": [{"key": "team-main", "week": {"used": 42.0}, "five": {"used": 10.0}}]}`. The run stops before a call when `week.used` or `five.used` reaches `stop_at_week_percent` or `stop_at_five_percent`. |

Check what is usable on this machine:

```bash
glyphwerk ai providers --config glyphwerk-ai.json
```

## Drafting

```bash
# plan first: batches and prompt size, no calls
glyphwerk ai suggest --config glyphwerk-ai.json --catalog catalog.json --profile profiles/firered_bpre.json --dry-run
# then draft, with the glossary in prompt and check
glyphwerk ai suggest --config glyphwerk-ai.json --catalog catalog.json --profile profiles/firered_bpre.json \
  --glossary terms_de.json --limit 200 --out catalog.json
```

How a draft is accepted:

1. Each batch goes out with each entry's window limits, byte budget, context and the glossary terms that apply.
2. Each answer is checked with `glyphwerk l10n check` rules (encoding, control codes, width and lines per page, byte budget, glossary).
3. Failing drafts are sent back once, together with their findings. Drafts that still fail are not written; the run reports them.
4. Accepted drafts are stored with `"review": "ai"`. PO export marks them `#, fuzzy` and XLIFF export marks them `state="initial"`. A human confirms them in Weblate, Crowdin, Poedit or your review tool, and the import removes the mark.

Exit codes: 0 when every draft was accepted, 1 when some were rejected, 3 when the budget or quota stopped the run.

## Privacy

Your catalog text goes to the provider you configured, under that provider's terms. Pick a local `openai` endpoint if the text must not leave your machine.
