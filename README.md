# agent-ledger

**Who used what?** A usage ledger for several AI agents sharing one Claude subscription.

You run a few agents on one machine and one plan: a code-review bot that calls
`claude -p` for every pull request, a nightly job that writes a report, and your
own interactive Claude Code sessions. Then the plan's usage limit is hit at 3pm
and nobody can say which of them burned it. `agent-ledger` collects the usage
counts each of them already leaves behind, attributes them to agents, and
answers three questions:

- **How much did each agent use?** `agent-ledger report --since 7d`
- **What does that look like day by day?** `agent-ledger report --html usage.html`
- **Is it safe to start a big batch now?** `agent-ledger check --budget 8M --window 5h`

It is a small, dependency-free Python package (3.11+) that works on Windows,
macOS and Linux.

## Sources

| Source | What is read | Agent name |
|---|---|---|
| Claude Code transcripts, `~/.claude/projects/<project>/<session>.jsonl` (and the `subagents/` transcripts beside them) | per assistant message: `message.usage` (input, output, cache-read, cache-write tokens), `message.model`, `timestamp`, message id | project folder name, or a mapping from config |
| `claude -p --output-format json` results, as files or logs | `usage`, `modelUsage`, `total_cost_usd`, `num_turns`, `session_id` | set per glob in config |
| The ledger file itself | every row | the row's `agent` |

Transcript usage is rolled up to one row per session, model and UTC day.
A response that Claude Code logs as several entries (one per content block) is
counted once. Subagent usage is counted under the session that started it.

The same session can turn up in more than one source (a `claude -p` run also
writes a transcript, and a wrapper may `record()` it as well). Rows carry the
session id, and for each session only the most explicit source is kept:
ledger, then `claude -p` result, then transcript.

## Privacy

Only usage counts are read. The transcript collector skips every line that has
no usage block before parsing it, and from the lines it does parse it takes the
fields in the table above and nothing else: no prompts, replies, tool calls,
file paths or working directories. The `claude -p` collector ignores the
`result` text. Nothing leaves your machine; the HTML report is a single file
with no external scripts, fonts or images.

## Install

```sh
pip install git+https://github.com/<you>/agent-ledger
# or, from a checkout:
pip install -e ".[dev]"
```

## The ledger

An append-only JSONL file (default `~/.agent-ledger/ledger.jsonl`, or
`$AGENT_LEDGER_FILE`), one row per line:

```json
{"at":"2026-01-10T12:00:00Z","agent":"reviewer","source":"claude-p","model":"claude-opus-5-5","input_tokens":20,"output_tokens":2500,"cache_read_tokens":50000,"cache_write_tokens":9000,"cost_usd":0.45,"turns":7,"session":"r1","repo":"example-repo","note":"PR 12"}
```

| Field | Required | Meaning |
|---|---|---|
| `at` | yes | UTC timestamp |
| `agent` | yes | who used it |
| `source` | yes | where the row came from (`record`, `claude-p`, `transcript`, ...) |
| `model` | yes | model id, `unknown` if not known |
| `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens` | yes | token counts |
| `repo`, `cost_usd`, `turns`, `note`, `session` | no | omitted when empty |

Any tool can add a row. From Python:

```python
from agent_ledger import record

record(
    "nightly-report",
    model="claude-opus-5-5",
    input_tokens=1200,
    output_tokens=8000,
    cache_read_tokens=150_000,
    note="weekly summary",
)
```

Writers take an exclusive lock on a sidecar `ledger.jsonl.lock` (`msvcrt` on
Windows, `flock` elsewhere), so several agents can append at once without
interleaving lines, and readers are never blocked.

From a shell, for example in a review agent's wrapper script:

```sh
claude -p "$PROMPT" --output-format json > run.json
agent-ledger record reviewer --from-claude-p run.json --note "PR 42"
```

## Reports

```console
$ agent-ledger report --since 7d
Usage since 2026-01-04 12:00 UTC  (rows from: ledger 9, transcript 41, claude-p 12)

agent           sessions  input  output  cache write  cache read   total   est. $
--------------  --------  -----  ------  -----------  ----------  ------  -------
interactive           14  21.0k   2.31M        8.12M        310M    321M  $122.40
reviewer              12  6.40k   1.02M        3.90M       96.5M    101M   $45.70
nightly-report         7  2.10k    310k         880k       20.1M   21.3M    $9.10
--------------  --------  -----  ------  -----------  ----------  ------  -------
TOTAL                 33  29.5k   3.64M        12.9M        427M    444M  $177.20

est. $ = estimated cost at API list prices, not a bill: subscription usage
is not charged per token. * = some rows had no price for their model.
```

(Numbers above are illustrative.)

- `--since 7d` (also `24h`, `2w`, or an ISO date like `2026-01-01`)
- `--by agent|day|model|repo|source`, or several: `--by agent,model`
- `--html usage.html` writes a standalone report: a stacked daily chart per
  agent (inline SVG; at most seven agents plus "Other"), tables by agent, model
  and day. `--chart output|uncached|all` charts tokens instead of estimated cost.
- `--json` for machines, `--raw` for exact counts
- `--agent NAME` (repeatable) to filter; `--no-transcripts`, `--no-ledger`,
  `--claude-p AGENT=GLOB` to choose sources

### About the cost column

Subscription usage is not billed per token. The `est. $` column prices each
row at API list prices from a per-model table (longest model-id prefix wins;
defaults as of 2026-11, cache writes at the 5-minute rate) so that agents
using different models and cache patterns can be compared in one unit. Treat
it as a weight, not a bill. Override or add prices in the config file. A model
with no price falls back to the `cost_usd` on the row, if any, and is marked
`*`.

## Budget check

Before a big batch job:

```sh
agent-ledger check --budget 8M --window 5h || exit 1
```

```console
$ agent-ledger check --budget '$40' --window 5h
WARN: estimated cost in the last 5h: $34.10 of $40.00 (85%, 23 rows)
```

Exit codes: `0` OK, `1` at or above `--warn-at` (default 0.8) of the budget,
`2` over the budget or a usage error. The budget is tokens (`8M`, `750k`) or
estimated dollars (`$40`). Token budgets count `uncached` tokens by default
(input + output + cache writes), because cache reads are usually most of the
raw total; use `--metric all` or `--metric output` to change that.

Anthropic does not publish subscription limits as token counts, so pick a
budget from your own history: run `report --by day` over a window that hit the
limit and use what it shows.

## Configuration

Optional TOML at `~/.agent-ledger/config.toml`, `$AGENT_LEDGER_CONFIG`, or
`--config PATH`. See [`examples/config.toml`](examples/config.toml) for every
key: ledger path, transcript folder and agent mapping (glob on the project
folder name, with `ignore = true` to skip one), `claude -p` result globs per
agent, price overrides, and budget defaults.

## Development

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"      # .venv\Scripts\pip on Windows
python -m ruff check . && python -m ruff format --check .
python -m pytest -q
python scripts/check_public.py
```

Tests use small hand-made fixtures in `tests/fixtures/`; no real usage data is
in this repository.

`scripts/check_public.py` fails if a file that git would publish (tracked, or
new and not ignored) contains an email address, a private IPv4 address, or any
word from a local, gitignored `.private-words` file. Run it before each commit.

## License

MIT
