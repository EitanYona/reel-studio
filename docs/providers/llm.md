# LLM providers

The LLM writes and reviews scripts, and plans series (`outline`, `script` and `review` stages, run by `worker-llm`). Pick a provider with `LLM_PROVIDER` in `.env`; `studio.yaml` reads it as `llm.provider`.

| `LLM_PROVIDER` | Needs | Billing | `$` in `studio status` |
|---|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`) | Per token, on your API account | Money, from `llm.prices_usd_per_mtok` |
| `claude-code` | `CLAUDE_CODE_OAUTH_TOKEN` | Your Claude Pro or Max plan | A usage gauge, not money |
| `fake` | nothing | none | `0` |

Every provider returns JSON that matches the stage's schema. A short system prompt names the channel and its `language`; the stage's prompt file is the user message.

## Models and effort (both real providers)

```yaml
llm:
  models:
    write: claude-opus-5-5     # outline and script stages (model: write)
    check: claude-sonnet-5-5   # review stages (model: check)
  effort:
    write: high
    check: medium
```

A pipeline entry's `model:` is a key into `llm.models`, or a literal model id. Its `effort:` overrides `llm.effort.<key>`. When neither is set, effort is `medium`. See [configuration.md](../configuration.md#pipeline-entries).

## `anthropic`

Calls the Anthropic Messages API through the official Python SDK. Get a key at https://console.anthropic.com/settings/keys.

```sh
# .env
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=sk-ant-api...
```

| Behaviour | Detail |
|---|---|
| Output | Structured output (`output_config.format: json_schema`), up to 16000 tokens. |
| Server-side fallback | Requests opt in to the API's server-side fallback (beta `server-side-fallback-2026-07-01`, `fallbacks: "default"`), so the answer may come from a different model than the one asked for. The cost row records the model that answered. |
| Timeouts and retries | The SDK times out after 600 s and retries twice by itself. After that, the job queue retries with backoff. |
| Retried by the queue | Rate limits (429), 5xx errors, connection errors and timeouts, and output that hits `max_tokens` or is not valid JSON. |
| Not retried (the job fails) | A bad key (401/403), a bad request (400), an unknown model (404), and a refusal. |

### Cost table

`usd = input_tokens × input + output_tokens × output`, divided by 1,000,000. The prices come from `llm.prices_usd_per_mtok`, and are used for `studio status` and the daily budgets:

```yaml
llm:
  prices_usd_per_mtok:
    claude-opus-5-5:   {input: 4.0, output: 20.0}
    claude-sonnet-5-5: {input: 2.0, output: 10.0}
```

| Model | Input, USD per million tokens | Output, USD per million tokens |
|---|---|---|
| `claude-opus-5-5` | 4.0 | 20.0 |
| `claude-sonnet-5-5` | 2.0 | 10.0 |

The cost uses the price of the model that answered, and falls back to the price of the model that was asked for. A model with no row counts as 0, so it is not limited by the budgets. Add a row whenever you use a new model, including a fallback model, and update the rows when prices change.

## `claude-code`

Runs `claude -p` (the Claude Code CLI) on your Claude subscription. There is no API billing. The usual plan usage limits apply.

1. On any machine where you are logged in to Claude Code, create a long-lived token:

   ```sh
   claude setup-token
   ```

2. Put the token in `.env` (`./setup.sh` does this for you):

   ```sh
   LLM_PROVIDER=claude-code
   CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat...
   ```

3. Run `docker compose up -d` and then `./studio.sh doctor`. `llm` should read `OK    llm: /usr/local/bin/claude, token in CLAUDE_CODE_OAUTH_TOKEN`.

| Behaviour | Detail |
|---|---|
| Bundled CLI | The image installs `@anthropic-ai/claude-code` at build time. The version is the `CLAUDE_CODE_VERSION` build argument, `2.1.323` by default. To change it, see [upgrading.md](../upgrading.md#bumping-the-claude-code-cli). |
| Call | `claude -p --output-format json --tools "" --strict-mcp-config --model <model> --effort <effort> --system-prompt <system> --json-schema <schema>`. The prompt is sent on stdin. |
| `$` | The CLI reports what the tokens would cost on the API (`total_cost_usd`). On a subscription that is a usage gauge, not money charged. It still counts toward `limits.daily_budget_usd` and `budget.daily_usd`, so the budgets cap usage. |
| Timeout | `llm.timeout_seconds`, 900 by default. A timeout is retried. |
| Binary | `llm.claude_binary`, `claude` by default (found on `PATH`). |
| Retried | Usage limits and transient errors: the queue retries with backoff. |
| Not retried | Login errors (`claude is not logged in: ...`). Fix the token, then run `docker compose up -d`. |

Outside Docker, with no token in the environment, the CLI uses this machine's own `claude` login. Inside a container, `doctor` fails unless `CLAUDE_CODE_OAUTH_TOKEN` is set.

### The agent workspace

`claude -p` is an agent, so each call runs locked down. Only the prompt and the schema reach the model.

| Control | What it does |
|---|---|
| No tools | `--tools ""`: the model cannot read files, run commands or browse. |
| No MCP | `--strict-mcp-config` with no config loads no MCP servers. `ENABLE_CLAUDEAI_MCP_SERVERS=false` also turns off claude.ai connectors. |
| Private folder per call | The CLI runs in a fresh `agent-*` folder (mode `0700`) inside the job's own temp workspace. The folder is deleted when the call ends. It is outside any repo, so no `CLAUDE.md` is loaded, and no other job's files are in reach. |
| Allowlisted environment | The CLI gets only `PATH`, `LANG`, `LC_ALL`, `TZ`, `TMPDIR`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY` (and their lowercase forms), `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_BASE_URL`. It also gets `HOME`, `ENABLE_CLAUDEAI_MCP_SERVERS=false` and `DISABLE_AUTOUPDATER=1`. `DATABASE_URL`, the S3, Postiz, Telegram and SMTP secrets, and everything else are left out. |
| Own `HOME` | When a token or key is set (any of `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`), `HOME` is an empty `home/` folder inside the private folder. The CLI cannot read the worker's config or an earlier call's state. Without a token, the real `HOME` is kept so that a local `claude` login works. |
| No self-update | `DISABLE_AUTOUPDATER=1`: the CLI stays at the version in the image. |

Code: `studio/providers/llm_claude_code.py`.

## `fake`

No network and no key. It returns canned JSON with the right shape: a five-line script about the topic, a review that always passes, and an outline with the number of episodes that was asked for. It costs `0`. The voice, render and publish stages are still real, so it is the quickest way to check a new install:

```sh
./setup.sh --llm fake --yes
```

Switch to a real provider later by running `./setup.sh` again, or by setting `LLM_PROVIDER` and the key in `.env`, then running `docker compose up -d`.
