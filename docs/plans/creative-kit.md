# Plan: creative kit

**Problem.** The generic templates give bland videos. There are no characters and no style, only basic writing rules. Good channels rely on four things:
- a written style;
- a fixed cast and set of locations;
- strict writing rules;
- independent checks before anything is voiced.

**Goal.** Give each channel its own *kit* of those things, drafted by the LLM from the onboarding answers and owned and edited by the user.

The defaults are generic and written fresh. They carry the method only: no content, cast or brand from any existing channel.

## 1. Kit files (per channel, in `channels/<slug>/kit/`)

| File | Holds | Who reads it |
|---|---|---|
| `style.md` | Look, built on the onboarding `look` from `studio/looks.py`: palette, typography, mood. Shot rules: a change every 2–3 s, a label on every shot. Motion rules and safe areas. | director, render |
| `rules.md` | Writing rules (the defaults are in §2), plus channel-specific rules the user adds | writer, reviewer, gates |
| `cast/<id>.yaml` | `name`, `role` (one plain line), `look` (fixed description), `outfit`, `colours`, `identifier` (the one instantly recognisable feature), `expressions`, `voice` (for quotes), and in phase 2 `draw:` params (body, hair, outfit, accessories) | writer (names, voice), director, render |
| `sets/<id>.yaml` | Place, what makes it read as that place at phone size, palette or grade, and phase 2 `draw:` params | director, render |
| `props/<id>.yaml` | Object, short description, phase 2 `draw:` params | director, render |
| `kit.yaml` | Version and generated-from answers (niche, audience, formats, look, references) | `kit check`, regenerate |

Rules:
- **Cast lock.** The outline step picks 2–4 cast ids per story (serial) or per video. It stores them in the story's existing `meta` JSON (`meta.cast`, `meta.sets`), so **no migration** is needed.
- **Additive edits only.** To change a character, add a new id. Finished episodes stay reproducible.
- **No kit means today's behaviour.** Every kit variable resolves to `""`, and existing templates and channels load unchanged.

## 2. Default writing rules (`rules.md`, tunable)

Each rule is written in my own words. Where a rule can be checked mechanically, the **Lint** column says so.

| Rule | Default | Lint |
|---|---|---|
| Hook is line 1 | Line 1 is a hook of at most 12 words, with the striking part first: a concrete picture, a stake or a surprising number. Never open on a date, a place, a source or a name the viewer doesn't know. | words ≤ 12; no source opener |
| Every video is someone's first | Re-introduce each person by name and role on first mention, and again when they return. Restate what the viewer must know. | — |
| Series chain | Episode 2 and later: line 1 is still the hook, then one short recap line (at most 15 words) that names who and what. The next line picks up the exact moment the last episode stopped. (`recap: line` by default; `none` turns it off.) | recap line present and ≤ 15 words |
| Cliffhanger | Every non-final episode ends at most 12 words before a result. A visible action in progress beats a question. The final episode resolves the story and echoes the opening. | words ≤ 12; flat-ending words |
| Clarity | A ten-year-old who sees this one video once can follow it. One idea per sentence. Every step has its "because". A needed term gets a few-word explanation. | sentence ≤ 22 words |
| Numbers | Spoken as words in narration. On-screen labels may use digits. | digits or symbols in `say` |
| Length | Shorts 80–135 words (about 30–50 s). Long format paced by section. | word range |
| Voice | Present tense, concrete nouns and verbs, varied sentence length. No filler, no stock "AI" phrasing. | list of filler phrases (our own list); flat-rhythm check |
| Facts | Each factual line traceable to a claim. Disputed details worded so they are true in every version, or cut. Honest qualifiers. | — (gate) |
| Ending | No calls to action in narration. One complete line the viewer would repeat. | CTA phrase list |
| Picture | Every line can be filmed. Sound-off viewers still follow. Every spoken number or name becomes an on-screen label of at most 4 words. | label present per shot |
| Variety | No two hooks in a batch start with the same three words. | batch check |

`studio kit check` runs the lint column with no LLM and also validates the kit files (schema, ids referenced by the cast lock exist, colours valid). Its output is ERROR or WARN, `--json`. The same lint runs as a free, non-LLM `lint` stage before `review`.

## 3. Commands

- `studio kit generate <channel> [--refs <paths or urls>] [--update]`: the LLM drafts `style.md`, `rules.md` (the defaults plus niche-specific rules), 3–5 cast members, 3–6 sets and a few props from `niche`, `audience`, `formats`, `look` and optional references.
  - Transport is stack-write, because it needs the LLM and writes channel files.
  - Idempotent like `channel create`: an existing kit requires `--update`, and user edits are never silently overwritten.
- `studio kit check <channel>`: plain transport, no DB or LLM.
- `studio kit show <channel>`.
- `channelgen.create_channel` calls generate once at the end when an LLM is configured. It falls back to static defaults from `templates/kit/` otherwise.
- All verbs: `--json` with one object, listed in `help --json` and `docs/cli.md`.

## 4. How stages read the kit

New prompt variables, substituted with `str.replace` like today. A variable is empty when there is no kit.

| Variable | Content |
|---|---|
| `{kit_rules}` | `rules.md` |
| `{kit_style}` | `style.md` |
| `{kit_cast}` | the locked cast: name, role, identifier and voice per line |
| `{kit_sets}` | the locked sets, one line each |
| `{kit_catalog}` | all cast and set ids with one-line descriptions (for the outline step to pick from) |

The `Script` contract changes in an add-only way. Each `Line` gets optional fields:
- `shot`: `set`, `cast[]` with pose and expression, `prop`, `camera` (`push | pull | pan | hold | shake`), `label`;
- `why`: one short reason the shot keeps the viewer.

The renderer ignores these fields in phase 1 and uses them in phase 2. The director writes them as the `shots` stage.

**Gates.** These are generic stages in the templates, all `on_fail: script`, with capped rounds. A copy gate never parks a story: after the cap, its notes become warnings.

| Stage | Role | Model | What it checks |
|---|---|---|---|
| `lint` | code | — | §2 lint column (free) |
| `cold_read` | llm | check | A fresh reader sees only this episode and the one before. It answers who, where, what's at stake and why each step happened. It may block only for an unexplained person, term or cause, a broken chain, or a spoiled cliffhanger (at most 3 blocks). |
| `fact_check` | agent (web tool) if `agent` provider set, else llm | check | Lists the claims, flags unsourced, disputed or overstated ones, and proposes a safer wording. The llm-only mode can't browse, so it only flags claims. **On by default for non-fiction** (history, science, news, explainers) and **off for fiction**. `kit generate` sets `kit.yaml: fact_check: web \| flag \| off` from the niche and format, and the user can override it. |
| `hook` (optional) | llm | check | Writes 3 alternative hooks and cliffhangers, then a blind score picks the best. Never blocks. |

**Cost:** each episode needs about 2–4 extra `check`-model calls, which is a few cents and fits in `budget.daily_usd`.

**Templates:**
- `facts` gets `lint → cold_read → fact_check`.
- `serial` gets `lint → cold_read` (plus `fact_check` when the niche is factual).
- `longform` gets all of them.

## 5. Onboarding (at most two new questions)

1. **"Characters?"** Choices: *a small recurring cast (recommended for stories)*, *one host*, or *no characters (text and shapes only)*. The default is picked by niche: stories and serial get a cast, facts and lists get one host.
2. **"Any reference? (optional)"** A channel URL, image paths or a sentence about the look you want. Default: none.

Look, niche, audience and format are already asked. The kit is generated right after channel creation and before the preview, so the first preview already uses it.

## 6. Rendering phases

| Phase | What ships | What changes on screen |
|---|---|---|
| **1: kit as text** | kit files, `kit generate/check/show`, lint stage, cold-read and fact gates, kit variables in all template prompts, the shot fields in the script | **Writing improves a lot.** Visuals barely change: the palette and typography come from `style.md`, and shot labels follow the rules. |
| **2: code-drawn cast** | a parametric character, set and prop renderer from the `draw:` params. The renderer composites cached sprites per (character, pose, expression), places them per the shot plan, and applies camera moves and labels. | Consistent, free characters in every shot. See the spike below. |
| **3: image provider (optional)** | an `image` provider (user's own key) that turns cast and set descriptions plus reference images into stills, cached per asset id and kept consistent through reference images | A richer look, at a cost per asset, with consistency managed by caching. |

**Spike result** (`spikes/characters/`):
- **Quality:** usable flat-cartoon quality, consistent by construction.
- **Speed:** about 125 ms per character draw, so phase 2 has to cache sprites.
- **Still needed:** a short design pass on proportions, and a 3/4 view.

## 7. Order of work (Phase B, after the onboarding PR is merged and the owner says yes)

1. Kit schema, `templates/kit/` defaults, and `kit check` with the lint and its tests.
2. `kit generate` with a FakeLLM branch, plus `channelgen` and onboarding hooks.
3. Prompt variables, the shot fields, and the gates in all three templates. The demo channel still renders unchanged.
4. Phase 2 renderer, in its own PR, if the spike is approved.

## 8. Owner decisions (2026-12-01)

- **Series recap line:** on by default. Each episode after the first has one short recap line.
- **Flat cartoon:** the default free-tier look. A premium look comes later, through more styles or image generation with the user's own key (phase 3).
- **Fact gate:** web check on by default for non-fiction (history, science, news, explainers), off for fiction. Set at `kit generate` from the niche and format; the user can override it.
