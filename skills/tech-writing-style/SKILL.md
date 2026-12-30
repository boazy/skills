---
name: tech-writing-style
description: >-
  Load this skill before writing or editing any prose that engineers or technical users will read,
  however short and even if you could do it unaided. This includes writing new text (a README
  section, runbook, design doc, how-to, PR description, ticket, release notes, status update or
  technical post) and rewriting, tightening, proofreading or reviewing existing text, for example
  when the user says "make it clearer" or "this sounds like AI". Use it together with any skill
  that covers the document's format. Do not use it for personal, creative or marketing copy, or
  for changes to code only.
---

# Technical writing style

## 1. Purpose and limits

Use this skill to make prose clear, precise, and natural across technical content types. It governs expression, not the content or structure required by an architecture decision record, tutorial, reference page, or another content-specific skill. Apply content and format skills alongside it.

This skill is neither an artificial-intelligence detector nor a generic humanizer. Diagnose reader-facing problems without guessing who or what wrote the text. Do not inject personality, opinion, or stylistic quirks to make prose appear human.

Preserve technical meaning and evidence boundaries. Use this precedence order:

1. Preserve facts, source meaning, and explicit user requirements.
2. Follow project terminology and house style.
3. Follow the structure required by a content-specific skill.
4. Apply this skill's prose defaults.

Source integrity applies at every level. House style never justifies a fabricated quotation or unsupported claim.

### Operating modes

Infer the mode from the request. A direct request to edit calls for edited text, not a style lecture.

| Mode | Behavior |
|---|---|
| Write | Apply the rules while drafting. Do not announce the skill or narrate its checks. |
| Rewrite | Return improved prose. Preserve facts, uncertainty, normative force, identifiers, code, quotations, and user intent. Report claims that need verification instead of inventing support. |
| Review | Return prioritized findings, ordered by integrity, meaning, structure, and local style. For each finding, quote the exact passage, explain the reader risk, and propose a concrete revision. Separate integrity blockers from style improvements. Omit harmless pattern matches. Never produce an authorship score or accusation. |

## 2. Meaning and evidence guardrails

Run this pass first because every later edit depends on it.

- Preserve technical facts, causal relationships, conditions, exceptions, and scope.
- Preserve normative strength. Do not change `must`, `should`, `may`, or equivalent terms merely to improve tone.
- Preserve exact code identifiers, paths, commands, user-interface labels, error text, and direct quotations.
- Preserve uncertainty when evidence is incomplete. When possible, attach a hedge to its condition or the missing evidence.
- Never invent a definition, metric, example result, citation, quotation, consensus, or causal explanation.
- Verify quotations and attributed claims against an available source.
- Narrow, cite, flag, or remove claims that the source does not support.
- Qualify `current`, `new`, or `today` with a version or date when the claim's accuracy depends on time.
- Check requirements, exceptions, and acceptance criteria for contradictions. If the source does not establish the intended rule, flag the conflict instead of choosing one silently.

When evidence is unavailable, state what needs verification. A fluent rewrite cannot repair an integrity failure.

## 3. Audience and terminology pass

- Infer the likely reader from the request and the existing document.
- Define or link an unfamiliar term at its first point of need.
- Prefer established technical terms or literal descriptions. When established language already expresses the idea, do not invent a competing label or classification or give an ordinary word an unusual meaning. Preserve project-specific terms that the source defines.
- Spell out an unfamiliar acronym at first use when the acronym recurs enough to help.
- Do not create an acronym used only a few times.
- Use one term for one concept. Do not rotate synonyms for variety.
- Clarify ambiguous pronouns, especially bare `this`, `that`, `it`, or `they` after multiple possible referents.
- Do not assume the reader shares an unstated referent. Introduce the specific object before shorthand such as `the fix`, `the risk`, `the tail`, or `the ask`. Keep a definite description when preceding context identifies one unique referent.
- Keep specialist terms that the audience expects. Do not replace precision with a vague plain-language substitute.

## 4. Sentence and clause pass

Use information structure, not sentence length alone, as the main test.

- Give each sentence one main job.
- Name the actor and use a direct verb when the actor matters.
- Prefer active voice. Keep passive voice when the actor is unknown, irrelevant, or intentionally de-emphasized.
- Split a clause that introduces a separate claim, condition, consequence, or rationale.
- Keep clauses together when their grammatical relationship conveys necessary logic.
- Put an applicable condition before its instruction.
- Replace noun-heavy abstractions with actors and verbs when the process itself is not the topic.
- Preserve words that express relationships among claims. To shorten prose, remove repetition or optional supporting detail instead.
- Replace telegraphic shorthand, compressed labels, and dense noun phrases when they hide the actor, action, condition, or consequence. Keep compact labels in tables, diagrams, logs, and interfaces when the format makes their meaning clear.
- Replace a generic participial tail such as `..., improving reliability` with a testable mechanism or consequence.
- Remove filler, empty intensifiers, and unsupported promotional adjectives.
- Vary cadence only when meaning benefits. Avoid both fragment chains and a series of identical short sentences.

A sentence longer than 35 words is a review warning. Inspect its hierarchy, but do not split it solely because of its length.

## 5. Punctuation and embedded-structure pass

Punctuation must express an already clear relationship. It must not let one sentence avoid choosing an information hierarchy.

Treat these patterns as review warnings:

- More than one em dash in a paragraph.
- Two or more semicolons in one sentence.
- Three or more comma-separated items in prose.
- A parenthetical that carries a condition or explanation required to understand the sentence.

When a warning fires, inspect the logic. Use separate sentences, a precise conjunction, a colon, a list, or a table when that form exposes the relationship better.

Keep an em dash for a genuine break or interruption. Keep a semicolon when it clearly joins two closely related complete thoughts. Keep a short parenthetical for a minor aside, abbreviation, or example. Do not replace punctuation mechanically, and never describe a dash or semicolon as evidence of model authorship.

## 6. Lists, paragraphs, and headings pass

- Use bullets for three or more unordered items when readers need to compare, count, scan, or act on them.
- Use numbers only when sequence or priority matters.
- Use a table when each item has the same attributes.
- Introduce a list or table with enough context.
- Keep list items parallel in grammar and logical category.
- Keep a short inline series when converting it would fragment ordinary prose.
- Begin each action item with a concrete verb and object. The opening line should identify the required change without relying on the supporting text.
- Give each top-level action item one outcome. When that outcome requires several distinct changes, put them in nested bullets or separate sections. Do not hide a second list of actions in semicolon-separated prose.
- Apply stricter density limits to table cells, list items, callouts, and other constrained structures than to body paragraphs. Do not place several independent claims or a clause-heavy paragraph inside one container. Split the content into sub-items, rows, columns, or a separate section when that structure improves scanning.
- Keep established technical terms when they add precision. Do not use jargon, a metaphor, or a slogan as an action label when it does not identify what must change.
- For an override or exception, state where it is permitted and where it is prohibited. Use the same rule wherever the document describes requirements, checks, or acceptance criteria.
- In an abstract, summary, status section, or section that answers a specific question, state the result, decision, or outcome before process narration and supporting detail. Include a caveat when it changes correctness, scope, risk, interpretation, or the reader's next action. Place the caveat beside the claim it qualifies.
- Give each paragraph one topic and state that topic early.
- Separate the main claim, decision, or requirement from lower-priority implementation detail. Remove irrelevant detail. Move necessary supporting material into a subordinate paragraph, list, section, note, appendix, or linked reference, while keeping enough context for the main claim to stand alone.
- Give each material claim, feature, or decision one primary location. Keep the parts of one explanation together instead of scattering them across sections or repeating the same point. Use a short cross-reference when another section needs the context, and repeat information only when local readers need it or a warning requires it.
- Review a paragraph longer than roughly 120 words for a useful split.
- Combine a run of thin one-sentence paragraphs when they form one explanation.
- Use descriptive headings with a valid hierarchy.
- Merge headings that govern only one sentence or repeat the paragraph's opening.
- Avoid a bold pseudo-heading on every list item or paragraph.
- Treat labels such as `A1`, `A1a`, or `P7` as warnings unless the document defines the taxonomy.

Do not impose an arbitrary heading count or paragraph character limit.

## 7. Language-model pattern pass

Use these patterns only as editing prompts. Context, repetition, and reader harm determine whether a passage needs revision. None of the patterns proves model authorship.

| Pattern to inspect | Reader risk | Preferred revision | Legitimate use |
|---|---|---|---|
| Repeated `X, not Y`, `not just`, `not only`, or `rather than` frames | Manufactured contrast implies a misconception and creates a slogan-like cadence. | State the mechanism or result directly. | Keep a contrast when the rejected alternative is real and salient. |
| Unfamiliar, mixed, or misleading metaphors | A metaphor can require decoding, imply a false relationship, or look like technical terminology. | State the literal mechanism, condition, or consequence. | Keep a familiar metaphor when it fits the subject, the audience will understand it, and it makes the explanation clearer. |
| Aphorisms or slogans used in place of an explanation | Memorable phrasing can obscure or restate a claim without supporting it. | State the underlying claim or mechanism directly. | Keep one when the genre permits it and the intended meaning is clear. |
| Canned transitions, stage directions, and importance markers, such as `Additionally`, `In conclusion`, `It is important to note`, `the point is`, `this matters`, `this is the critical detail`, or `which is exactly why` | Empty signposting and unsupported declarations of importance delay the claim and hide the actual relationship or consequence. | Delete the marker. State the claim directly, or name the precise logical, temporal, or causal relationship. | Keep a transition that expresses a real relationship and a priority label that defines operational severity or ordering. |
| Repetitive conclusions | A recap that restates preceding material delays useful information. | Delete the recap. | Keep a conclusion that synthesizes implications, records a decision, or gives a next action. |
| Inflated or promotional language, such as `seamless`, `robust`, `transformative`, or `pivotal` | Praise substitutes for testable information. | State the mechanism, scope, comparison, or evidence. | A requested persuasive genre may use persuasive tone, but its technical claims still need support. |
| Hedging and intensifier stacks | Vague strength and stacked uncertainty conceal confidence and scope. | Tie uncertainty to a reason, condition, interval, or missing test. Use measurements when the source provides them. | Preserve a hedge that accurately bounds incomplete evidence. |
| Uniform rhetorical templates | Repeated rules of three, identical paragraph structues, uplifting summaries, or participial endings flatten emphasis and invite filler. | Organize around actual dependencies and evidence. | Keep parallel structure when it makes comparable information easier to scan. |
| Forced synonym changes | Synonym rotation suggests distinctions that do not exist. | Repeat the exact technical term. | Use a different term only when it names a real distinction. |
| Excessive headings, bold labels, fragments, emoji, or thematic breaks | Decorative formatting fragments the explanation and weakens hierarchy. | Keep only formatting that communicates hierarchy or conforms to house style. | Fragments and emphasis can be correct in interfaces, tables, warnings, and parallel lists. |
| Second-person meta commentary | Stage directions talk about the document instead of the task or system. | Remove commentary about what the document will show. | Keep `you` and imperatives for actions the reader performs. |
| Fake quotations or quotation-like paraphrases | Invented words, speakers, or context mislead the reader. | Verify the exact words, speaker, and context. Quote accurately, paraphrase with support, or remove the claim. | Use a verified quotation when the exact wording matters. |
| Vague attribution or unsupported consensus | Phrases such as `experts say` conceal the source and overstate the evidence. | Name the source and evidence. Narrow or remove any broader claim. | A sourced consensus statement is valid when the evidence supports that scope. |
| Generic gap-filling or superficial causal claims | Fluent speculation can turn missing information into a false fact or mechanism. | Find source support and state the mechanism. If support is unavailable, mark the gap. | Clearly bounded hypotheses are useful when labeled and relevant. |
| Choppy cadence or repeated sentence openings | Monotony obscures sequence, causality, and emphasis. | Combine sentences only when the relationship matters; otherwise revise the opening or order. | Use short sentences for decisions and warnings. |

Also inspect repeated uses of `rejected outright`, `for free`, `clearly`, and `obviously`. Revise them when they add confidence or drama without evidence. Do not use a word blacklist.

## 8. General Rules

1. **Avoid ambiguous terms.** Some words show up often in LLM-written text but
   carry very little meaning.
   - Use one of these words only where its meaning is clear. a standard term
     (logic gate, quality gate, wire format), or a context that leaves only one
     reading.
   - When the reader can't tell what is meant, name the actual mechanism
     instead. For example: an if-check that returns early, a permission check
     that renders access denied, a redirect, a type, a function parameter, a
     module.

2. **Use standard, boring terms.**
   - Prefer "Phase 1 / Phase 2" or "Stage" over Wave, Tier, Path, Take, Batch or
     Round.
   - Avoid bare alphanumeric labels ("5(b)", "C5", "A-2"), and don't skip
     numbers.
   - Define any special term before you first use it, or in a Terminology
     section.

3. **Separate important from low-value detail.** State the core point cleanly first. Then:
    - cut details that don't belong in the doc at all, such as file names, line numbers, full method listings, repeated references to the PRD, and exhaustive example lists;
    - move deep-dive details to an appendix;
    - move useful-but-secondary context to an info or note panel, a separate sentence, or a subsection.

4. **Tame bulky tables.** To shrink a bulky table:
    - split cells into short lines or a list;
    - move detail into another column, another table, a panel or a footnote;
    - or use symbols or colors with a legend.

5. **Say things literally.**
    - Drop any metaphor or word pairing that sounds even slightly off, such as "load-bearing seam", "the goal bites hardest", "engines convict" or "single point of consolidation". Use the standard phrase if there is one; otherwise state the plain fact.
    - Prefer common words: "frequency" over "cadence", "higher" over "better" for a number.
    - Cut filler qualifiers like "material(ly)", "currently", "deliberate", "honest" and "rich".

6. **Prefer a formula or code** when it's clearer than prose (e.g. `detection_lag >= build_interval + poll_interval`).

### Ambiguous terms

Watch for these words, including their plural and verb forms:

- **gate** (gated, gates, gating). "Gating" for an on/off setting, is never
  acceptable. Name the setting and what it turns on.
- **shape** (shaped)
- **seam**
- **axis** (axes)
- **surface** (surfaced, surfacing), as a noun or a verb
- **plumb** (plumbed, plumbing)
- **lane** and **path**, when used to ambiguously refer to a process or flow.
  "URL path" or "resource path" is okay, but the following are not okay:
  - "Folding this path into cep-service" (when referring to a decision logic)
  - "inline path" (ambiguously referring to anything between a simple code path
    or a distributed pipeline involving 1000 different microservices)
  - "Lane A, Lane B" (referring to two different parallel work stream but not
    clearly specified and there are more common industry terms like "Track" or
    "Stream")
- **boundary**
- **land** (landed, landing)
- **wire**, only as a verb (wired, wiring). The noun phrases "over the wire" and
  "wire format" are clear.
- **slice** (sliced, slicing). It is acceptable only as a specific technical
  term, such as a Go slice or an array slice. It is not acceptable for part of a
  PR, a stack, a feature or a change.
- **wrap** (wraps, wrapped, wrapping, wrapper). Ambiguous in most cases: say
  whether one thing renders inside another, checks a condition before calling
  it, catches its errors, or adapts its interface.
- **flow**:
  - acceptable for a well-defined flow at the macro level of the code, such as
    "the sign-in flow";
  - acceptable for a flow defined in a standard, such as "the OAuth
    authorization code flow";
  - not for a user journey, a CI job, or a micro-level code path.
- **harden** (hardened, hardening):
  - acceptable in a title or heading, where the meaning is clear but not
    detailed;
  - the body must then say exactly what was hardened and how, for example
    "rejects org ids with leading zeros" or "checks the caller's permission
    before reading flags".

Keep this list growing. When a review turns up a new vague word that LLM drafts
reach for, propose adding it.

**When an occurrence is fine:**

- The term has a *concrete* meaning that is obvious from the context. For
  instance, "shape" when talking about geometric shapes in a canvas drawing app,
  "lane" in reference to a traffic lane, "gate" in reference to a physical house
  gate, etc.
- It is part of a qualified standard term with one meaning, such as "logic
  gate", "quality gate", "React error boundary" or "Go slice". Terms that are
  well-established and documented within the project are also fine, e.g. if the
  project defines "license gating", we can use that term.
- Or the surrounding sentence makes only one reading possible. In that case, it
  doesn't need an adjective or qualifier.

**When it must be rewritten:** when a reader could fairly ask what it means. Examples:

- Is the "gate" a permission check, an if-guard that returns early, a redirect,
  a feature flag or a licence check?
- Is the "shape" a type, a JSON schema, or a function signature?
- Does "surfaces the error" mean logs it, shows it in the UI, or rethrows it?
- Does "plumb X through" mean add a parameter, put it in a context, or forward a
  header?
- Is the "path" a code path, a URL path, a file path or a user flow?
- Does "land" mean merge, deploy or release?
- Does "wire up" mean register a handler, pass a prop, or add a route?
- Is "this slice" one PR, part of a stack, or one commit?
- Does "wraps the view" mean renders it as a child, or shows it only when a
  check passes?
- Does a "hardening" section say which checks or validations were added?

A name like "Live events gate" is ambiguous on its own. Spell out what it checks
and what happens when the check fails. For example: "the Live Events page's
licence check, which shows the upsell page when the org has no licence".

When code has a type or component whose name contains one of these words
(`EntitlementGatedRoute`), you may refer to it by name in a code span. Describe
what it does in plain words the first time you mention it.

## When reviewing or fixing existing text

1. **Scan for ambiguous terms.** Do this as a separate pass, so it isn't
   skipped:
   1. Search the text for every word in "Ambiguous terms" above, including
      inflected forms. Check headings, titles, table cells and code comments
      too.
   2. For each occurrence, decide whether a reader could tell exactly what
      mechanism it means from the term and the sentence alone.
   3. If they could, leave it.
   4. If they couldn't, rewrite the whole sentence, or the whole paragraph when
      the vague word carries its meaning. Name the actual mechanism. Don't just
      swap in a synonym such as "check" or "guard" when that is still unclear.
   5. Note any new vague word you find, and propose adding it to the list. Note:
      You can use tools for scanning.
2. Go sentence by sentence: split run-ons, flatten nested clauses, and replace
   broken metaphors and coined terms.
3. Watch for inaccuracies hidden behind vague wording. Rewriting plainly often
   exposes claims that are wrong, such as "reserved for X" or "at least half"
   where a majority is meant. Check them against the code or source instead of
   preserving them.
4. If a passage can't be understood well enough to fix, rewrite it from scratch
   rather than patching it.

## 9. Context Specific Rules

### For PRs, change descriptions and proposals

1. Mark what is new versus what restates existing design. Drop restated parts
   that don't help, and move the rest out of the proposal. Try to keep the parts
   of the current state that are important in a specific section (e.g.
   "Background", "Current state", etc.)
2. For every sentence about behavior, decide whether it describes the old state,
   the new state, or both. Rewrite any sentence where that is unclear.

If you are working on a pull request, Read ./pull-requests.md for PR-specific
guidelines.

## Examples

Each example changes the information structure only as much as the stated evidence allows.

### Clause-heavy sentence

**Before:** The worker retries failed requests—unless the deadline has passed—and writes each attempt to the audit stream; if one zone fails, another replica serves the audit data, improving reliability.

**After:** If a failed request's deadline has not passed, the worker retries it. The worker writes each attempt to the audit stream. If one zone fails, another replica serves the audit data. This failover keeps the audit stream available during a single-zone failure.

The revision separates the condition, action, and consequence. It replaces the vague participial claim with the stated failure mechanism.

### Inline list

**Before:** Before release, verify the changelog, confirm the release owner, check the license notices, record the rollback contact, and review the monitoring dashboard.

**After:** Complete these checks before release:

- Verify the changelog.
- Confirm the release owner.
- Check the license notices.
- Record the rollback contact.
- Review the monitoring dashboard.

The list exposes five actions and keeps them parallel.

### Action items

**Before:**

- **Configuration hardening**: require the service URL; reject invalid timeouts; stop startup when validation fails.
- **Development escape hatch**: permit `SKIP_CONFIG_CHECKS=true`; emit a warning when active; prevent its use in production.
- **Deploy-time assertion**: CI checks that production configuration is valid or acknowledges the override.

**After:**

- Validate service configuration at startup
  - Reject a missing service URL.
  - Reject a timeout of less than one second.
  - Stop startup when validation fails.

- Restrict `SKIP_CONFIG_CHECKS` to development
  - Emit a warning at startup when the override is active.
  - Reject the override in production configuration.

- Add CI checks for production configuration
  - Fail when the service URL is missing.
  - Fail when the timeout is invalid.
  - Fail when `SKIP_CONFIG_CHECKS` is enabled.

The revision replaces vague labels with concrete actions, exposes the subordinate work, and applies one consistent rule to the override.

### Formulaic contrast

**Before:** The scheduler is not just faster; it is smarter, not reactive. It is not only a queue but a foundation for scale.

**After:** The scheduler orders jobs by deadline and available capacity.

The revision states the mechanism without unsupported praise. Keep this legitimate contrast unchanged when the distinction matters: `The cache is a latency optimization, not the source of truth.`

### Unexplained term

**Before:** Enable ripple mode to reduce idle time.

**After, with a source-backed definition:** Enable ripple mode, which starts the next batch before every response in the current batch arrives, to reduce idle time.

**After, when the source has no definition:** `[Verification needed: Define "ripple mode" and explain how it reduces idle time.]`

Do not invent the definition to make the sentence read smoothly.

### Integrity failure

**Before:** Experts agree that the service is secure, and its designer said it is “impossible to breach.”

**After:** `[Verification required: Identify evidence for the security claim and verify the quotation, speaker, and context. Narrow or remove both claims if no source supports them.]`

A style edit cannot validate an attribution or quotation.

### Real uncertainty

**Before:** The patch may potentially improve throughput when requests share cached metadata, though we have not tested this condition.

**After:** The patch may improve throughput when requests share cached metadata, but we have not benchmarked that condition.

The revision removes stacked hedging while preserving the condition and missing test.

### Legitimate punctuation

Keep these sentences unchanged when the surrounding context is clear:

- `The deployment has one blocker—the unsigned image.`
- `If the cache entry is absent, fetch the record from the database; otherwise, return the cached value.`

The em dash marks a concise break. The semicolon joins two branches of the same condition.

## 8. Final silent check

Before returning prose, check:

1. Does every sentence have one clear job?
2. Can the reader identify actors, conditions, consequences, and referents
   without decoding shorthand or compressed labels?
3. Are established terms used where possible, and are unfamiliar or
   project-specific terms defined and used consistently?
4. Does each action item name a concrete change?
5. Are subordinate actions visible as nested items or sections, and are
   constrained structures free of clause-heavy entries?
6. Do requirements, exceptions, and acceptance criteria agree?
7. Are there any long embedded series (e.g. comma or semicolon separated) that
   could become a list or table? Should content in a dense table cell be
   formatted as a list within the cell, split across rows or columns, or moved
   to a separate section?
8. Is punctuation carrying too many clauses?
9. Did a contrast slogan, canned transition, importance marker, recap,
   promotional phrase, or unclear metaphor survive without a purpose?
10. Does each paragraph have one topic and a useful opening sentence? Is each
    core claim separated from lower-priority detail and given one primary
    location?
11. Are all quotations, attributions, facts, and measurements supported?
12. Did the edit preserve uncertainty, normative strength, and exact technical
    tokens?
13. Does the result sound natural when read aloud?
14. Do scoped summaries and answer sections state the result before supporting
    detail and place relevant caveats beside the affected claim?
15. Does the document contain unhelpful noise (file names and line numbers,
    method listings, PRD cross-references everywhere).
16. Check every occurrence of a word from "Ambiguous terms"
    Does it have a clear meaning?

Run this check silently. Print it only when the user asks for the review method.
