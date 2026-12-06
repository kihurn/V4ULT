# Organise by whole-note plan: design proposal

Status: proposal for review. Nothing here is implemented.

## 1. The existing architecture

Organise lives in `hub/src/v4ult_hub/organise.py` (748 lines) and is served as
`POST /app/v1/organise` and `/organise/body` (`dashboard_api.py:77`). The web preview is
`web/src/features/notes/OrganiseSheet.tsx`.

The pipeline today:

1. **Gate.** `organise_text` organises only a *raw* note, one with no `##` heading
   (`layout.is_raw`). A note with sections comes back unchanged, with its To do items listed
   (`_already`). Mixed CRLF/LF endings are refused.
2. **Parse.** `_units` turns body lines into `Unit`s: `title`, `head` (a short line that names
   a group), `line` (a point), `kept` (code, table, math, HTML, comments: carried with the line
   above, untouched). It reuses `format.protected` and `layout._kinds`.
3. **Rules label every line.** `_rule_labels`: a checklist heading keeps a list open, a line that
   starts like a job is `To do`, the rest `Notes`, and a deeper marker is `sub`.
4. **The model relabels lines.** `_ask` sends one question per line: the LINE, up to
   `_CONTEXT_BEFORE` lines before it and `_CONTEXT_AFTER` after it. The answer is an enum:
   `sub, same, Meeting, To do, Grocery list, Ideas, Notes` (`CHOICES`). Each call has
   `batch=1`. Ollama runs with `num_ctx: 4096` and `temperature 0`, with a 150 s budget per
   request (`labels.BUDGET_S`). Answers are cached per (model, prompt version, question).
5. **Sort and render.** `_sort` builds `Sorted` (title, preamble, sections of `Entry`s with
   one level of `subs`). `_render` writes Markdown deterministically.
6. **Lock.** `lock_problem` checks the result:
   - every line with words is still there, with its text unchanged;
   - protected blocks come back whole;
   - the only new words allowed are the five standard headings;
   - boxes are never ticked.

   If the model's result fails, the rules alone are tried. If that fails too, the API returns
   422 and the note is untouched.
7. **Preview.** The sheet shows sections and to-dos. Apply replaces the editor body only when
   the body still equals what was previewed ("The note changed since this preview").

The model, `format_model` (default `granite4.1:3b`), `format_url` and `format_num_gpu` are
settings. Clean up (`format.py`/`layout.py`) uses the same `Labeller`, and its lock serialises
one note at a time.

Memory consolidation (`sessions.py`, `writer.py`, `format.tidy_assistant`) is a separate path.
`tidy_assistant` takes no `Labeller`: it runs on rules only, so it shares neither the model nor
the lock.

## 2. Root causes of the limits

The review's diagnosis holds against the code.

| Symptom | Root cause in code |
|---|---|
| Cannot group by topic | The model sees one line and a small window (`_ask`), never the whole note. Section choice is local. |
| Headings are generic | The answer is a fixed enum (`CHOICES`), and the lock allows new words only in the five standard headings. Even a perfect model cannot write "Server migration". |
| Every new case needs a rule | Grouping intelligence that the model cannot express is pushed into regexes and thresholds (`_TODO_START`, `_names_topic`, `_starts_list`, `_SYNONYMS`, `_HEAD_WORDS`, `_LIST_WORDS` ...). |
| Shallow structure | `Sorted` has one level of `subs` and no nested sections. The model's only structural answers are `sub` and `same`. |
| Slow on long notes | One question per line (`batch=1`): N model calls per note, each re-reading the system prompt. Most notes hit the cache only when unchanged. |
| Already-structured notes get nothing | The `is_raw` gate, chosen deliberately so a second press is a no-op. |

Two items of the proposal already exist and should be kept, not rebuilt:
- preview before apply (OrganiseSheet);
- keep the note when validation fails (the lock, then 422).

## 3. Proposed architecture

**Recommendation: replace the label source, not the organiser.** Keep parse (`_units`), render
(`_render`), the lock, the API and the sheet. Swap the per-line enum questions for one
whole-note *plan*, which is validated and then converted to the existing `Sorted`. The rules
path stays as the fallback and as the "lines" mode for comparison.

```
body ──► _units (ids b1..bn) ──► plan prompt (whole note, or chunks)
                                       │ Ollama, JSON schema with id enums
                                       ▼
                                 validate(plan, units) ──fail──► rules (today's path)
                                       │ ok
                                       ▼
                              plan → Sorted ──► _render ──► lock_problem(+plan headings)
                                                                │ ok         │ fail
                                                                ▼            ▼
                                                             preview       rules → 422
```

### 3.1 Blocks

A block is today's `Unit` with an id (`b1`…`bn`):
- `title`, `head`, `line` units are blocks the model places;
- `kept` units (code, tables, math, HTML, comments) stay glued to the block above, as now, and
  are never shown verbatim;
- in the prompt, a kept run is a placeholder such as `[code block, 12 lines]`. That saves
  tokens, and the model cannot touch it.

Links, inline code and emphasis stay inside block text. The model never writes block text, so
it cannot alter them.

### 3.2 JSON schema (flat, for small models)

A flat schema is used rather than a recursive one. Small models follow flat arrays more
reliably, and the ids become enums, so a constrained decoder can emit only real references.

```json
{
  "type": "object",
  "required": ["title", "sections", "blocks"],
  "properties": {
    "title": { "enum": ["b1", "b2", null] },
    "sections": {
      "type": "array", "maxItems": 12,
      "items": {
        "type": "object", "required": ["id", "heading", "level"],
        "properties": {
          "id": { "enum": ["s1", "s2", "…", "s12"] },
          "heading": { "type": "string", "maxLength": 48 },
          "from": { "enum": ["b1", "…", "bn", null] },
          "level": { "enum": [2, 3] }
        }
      }
    },
    "blocks": {
      "type": "array", "minItems": "n", "maxItems": "n",
      "items": {
        "type": "object", "required": ["id", "section", "parent", "task"],
        "properties": {
          "id": { "enum": ["b1", "…", "bn"] },
          "section": { "enum": ["s1", "…", "s12"] },
          "parent": { "enum": ["b1", "…", "bn", null] },
          "task": { "type": "boolean" }
        }
      }
    }
  }
}
```

The enums are built per note.
- `from`: the section's heading *is* that block (a line like "grocery list??"). The heading
  text is then taken from the block, not from the model.
- `parent`: nesting (item → sub-point). Its depth is capped at 2 by the validator.
- Sections appear in array order, and a `level: 3` section nests under the previous
  `level: 2` one.
**Variant B (positional, smaller output).** Order is fixed and every block appears exactly once,
so `id` can be dropped. `blocks` becomes one entry per block in note order,
`[section, parent, task]`.
- Gain: it removes the missing or duplicate id failures entirely, and roughly halves output
  tokens.
- Cost: a small model may lose its place in a long positional array, which echoing the id
  prevents.
- The eval runs both and picks.

- Blocks keep **their original relative order inside a section**. The model chooses only
  membership and nesting, not order. That is the "no unnecessary rewriting" rule, enforced by
  construction.

### 3.3 Validation (pure Python, before rendering)

The plan is rejected, and the rules path runs instead, when any of these holds:
- a block id is missing, duplicated or unknown (coverage must be exact);
- a `parent` is in another section, comes later in the note, forms a cycle, or nests deeper
  than 2;
- a section is empty, or `from` points at a block that is not short enough to be a heading;
- a heading is empty, longer than 6 words, contains Markdown marks, or copies a whole block
  line without using `from`;
- the `title` block is not the first placed block;
- `task: true` on a ticked box. Ticked stays ticked, and nothing is ever ticked.

Then the existing `lock_problem` runs on the rendered text. It gets one change: an allow-list
of the plan's heading strings in place of the fixed five. New words can only appear as `##`
or `###` headings that the preview shows as new.

### 3.4 Long notes: no silent truncation

- Estimate prompt tokens (chars / 3.5, plus the system prompt). If the note fits within
  `organise_ctx` minus the room needed for the reply, use one call.
- Otherwise chunk at block boundaries, each chunk under the budget:
  - each call gets the headings found so far ("reuse these where they fit");
  - sections merge by normalised heading.
- Coverage is validated over the whole note, so a block that no chunk placed fails validation
  and the rules path runs. Nothing is dropped.
- If the deadline (`BUDGET_S`) runs out mid-way, the whole note falls back to the rules. The
  result is flagged `planned: false`, and the sheet says the rules were used.

### 3.5 Hardware fit (i5-1135G7, 16 GB, MX350 2 GB)

- Inference is effectively CPU. The MX350 can take a few layers through `format_num_gpu`, but
  2 GB of VRAM fits little of a 3–4B model.
- **Output size is the feasibility risk.** On this CPU, writing output is far slower than
  reading input.
  - The id-echo schema costs about 15–20 tokens per block, so a 40-block note is roughly
    800 output tokens, possibly near the 150 s budget on its own.
  - Today's per-line calls are not obviously costlier: Ollama reuses the cache for a shared
    prompt start, so the repeated system prompt is mostly not re-read.
  - The plan path is **not** assumed to be faster. That is unmeasured.
- Estimated wall times must be measured (§5), not assumed.
  - Proposed gate: p95 ≤ 120 s for notes up to 2k tokens on this laptop.
  - Today's 180 s client timeout stays.
- `num_ctx`, `num_predict`, the model and the budget become settings, not constants.

### 3.6 Three operations, kept apart

| Operation | Today | Proposal |
|---|---|---|
| **Clean up** (`format.py`) | Rules, plus model judgments (missed headings, term to bold), word-locked | Unchanged in this phase. Note: it is *not* purely deterministic today. Moving its model judgments out is a separate decision. |
| **Organise** | Line labels → fixed sections | Whole-note plan → dynamic sections. Words unchanged; only headings are new. |
| **Refine** (light rewording) | None | **Defer.** It contradicts the project rule "never re-serialise, keep bytes the user did not touch" and STYLE.md's "never reword". If built later: its own endpoint, a word-level diff with per-hunk accept, and never chained after Organise. |

### 3.7 Already-structured notes

Keep the `is_raw` gate in phase 1, so a second press stays a no-op. A later option is to plan
*within* each existing section only, and never across a user's own headings.

## 4. File-by-file plan

Hub (`hub/src/v4ult_hub/`):

| File | Change |
|---|---|
| `config.py` | Add `organise_mode: Literal["lines","plan"] = "lines"`, `organise_model: str = ""` (empty means `format_model`), `organise_ctx: int = 8192`, `organise_budget_s: float = 150`. |
| `labels.py` | Generalise the transport: `Labeller.ask_json(system, user, schema, *, num_ctx, num_predict, deadline) -> dict \| None`. It keeps the lock, timeouts, `trust_env=False` and the disk cache, keyed by (model, prompt version, note hash). It also returns Ollama's `prompt_eval_count`, `eval_count` and durations for the eval. `_ask` stays for the lines mode. |
| `plan.py` (new, ~250 lines) | `ids(units)`, `schema(units)`, `prompt()`, `chunks(units, budget)`, `validate(plan, units) -> str` (empty if ok), and `to_sorted(plan, units) -> Sorted`. Pure apart from the one `ask_json` call. |
| `organise.py` | `_build` picks plan or labels by mode. `Section` gains `level`, `Entry.subs` becomes a list of `Entry` (depth 2), and `_render` and `_lines_of` follow. `lock_problem(before, after, headings=frozenset(_STANDARD))`. `Organised` gains optional `planned: bool` and `new_headings: list[str]`. |
| `organise_examples/PLAN.md` (new) | The plan prompt's style guide and 3–4 worked examples. They are JSON plans for the existing `faq`, `lecture` and `meeting` inputs, plus one more. |
| `format.py` | `make_labeller` reads `organise_model` when it is set. No other change. |

Web (`web/src/`):

| File | Change |
|---|---|
| `lib/api.ts` | Add the optional `planned` and `new_headings` to `OrganiseResult`. |
| `features/notes/OrganiseSheet.tsx` | Mark new headings in the preview, and show "Organised by rules (model too slow or unsure)" when `planned === false` in plan mode. No new flow. |

Tests and eval:

| File | Change |
|---|---|
| `hub/tests/test_plan.py` (new) | Validator cases (missing, duplicate or unknown id, parent across sections, parent later, cycle, depth 3, long or marked heading, `from` misuse, ticking). Chunk merge. Deterministic render. Fallback to rules with a fake labeller. The lock with plan headings. |
| `hub/tests/test_organise.py` | Existing 44 tests unchanged (lines mode), plus plan-mode cases through `organise_text`. |
| `hub/tests/fixtures/organise_eval/<case>/` (new) | `in.md` and `gold.json` (see §5). |
| `hub/scripts/organise_eval.py` | `--mode lines\|plan\|both`, metrics, a JSON report and a side-by-side table. It stays read-only. |

Not touched: `sessions.py`, `writer.py`, `tidy_assistant`, `store.py`/SQLite index, MCP, REST
routes other than the two optional response fields, and the vault format.

## 5. Testing and evaluation

**Dataset**: about 32 notes, 4 per category:
- mixed;
- lecture;
- meeting;
- grocery and packing lists;
- technical docs with code and tables;
- already-Markdown notes;
- notes with uncertain information ("maybe 2pm??");
- long notes (over 4k tokens).

They are synthetic or scrubbed, with no personal notes in the repo.

**Gold format** (`gold.json`): labelled per block text, not as an exact `out.md`, since many
layouts are correct.
- `groups`: lists of line texts that belong together.
- `tasks` / `not_tasks`: line texts.
- `title`: the expected title, if any.
- `must_stay`: protected snippets.

**Metrics**, per mode × model:

| Metric | How |
|---|---|
| Preservation | Lock passes, and the word multiset is equal outside headings. Gate: 100 %. |
| Grouping | Pair-counting F1 between output sections and gold `groups`. |
| Tasks | Precision and recall against `tasks` / `not_tasks`. |
| Hallucination | New non-heading tokens (0 by construction). Headings rated by a human as supported or unsupported by the note. |
| Readability | Sections per 10 blocks, orphan sections of 1 block, max depth. Plus a blinded 1–5 human A/B on 10 notes. |
| Fallback rate | Share of notes where the plan failed validation or the deadline. Gate: ≤ 10 %. |
| Latency | Wall time p50/p95 per size band. |
| Resources | Ollama's `prompt_eval_count`, `eval_count`, `eval_duration`, and `/api/ps` `size_vram`. No new dependency. |

**Comparison rule**: `plan` replaces `lines` as the default only when all of these hold:
- preservation is 100 %;
- the fallback rate is ≤ 10 %;
- grouping F1 is at least 0.15 above `lines`;
- task F1 is no worse;
- p95 latency is within the gate.

Run 2–3 small instruction models through `--model`, so the choice stays configurable and
evidence-based.

## 6. Risks, trade-offs, compatibility

- **Small-model plan quality.** A 3B model may over-split or under-split. Mitigations: few-shot
  plans, the 12-section cap, orphan checks, and the fallback. The eval decides.
- **Heading hallucination.** It is the one place new words enter. It is bounded (≤ 6 words,
  no marks), shown as new in the preview, and still needs a human pass in the eval.
- **Latency on CPU.** Prefill of a long note can exceed the budget, and the chunking adds
  calls. The fallback keeps the result safe, but users may see "used rules" on long notes.
- **Model contention.** One `Labeller` lock serves Clean up and Organise. Longer plan calls can
  delay a Clean up press. The assistant tidy is rules-only and unaffected.
- `ask_json` is additive: `answers()` and `_ask` stay unchanged. Keep `keep_alive` short, and run the eval on an idle
  hub.
- **Cache hit rate drops.** It is keyed on the whole note, so any edit misses. That is
  acceptable, since Organise is pressed rarely.
- **Ollama structured-output support.** The current code already sends a JSON schema in
  `format`. Large enums (hundreds of ids) must be checked on the installed Ollama version
  before relying on them.
- **Backwards compatibility.**
  - `organise_mode` defaults to `lines`, so behaviour is unchanged until the eval passes.
  - The response fields are additive.
  - The label cache is versioned by prompt hash.
  - Already-structured notes still pass through.
  - Frontmatter is never sent.
  - Byte safety is unchanged: the editor applies only when the body still matches the preview.

## Open questions for review

1. Should Organise eventually touch notes that already have `##` headings, within sections
   only?
2. Should Clean up drop its model judgments to become fully deterministic, as the review
   implies, or keep them?
3. Is Refine wanted at all, given the no-rewording rule?
