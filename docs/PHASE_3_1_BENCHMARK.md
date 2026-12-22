# Phase 3.1 multilingual benchmark — realistic call questions

Purpose: measure factual accuracy and conversational quality in **German,
US English, Standard Albanian and Kosovo-Gheg** with questions a real caller
would ask — deliberately **not** copied from the approved-examples list (cross-
check before running; any verbatim overlap must be replaced). Run by WorkBuddy
on the owner's machine; results are recorded in the PR comment with the
`metrics.turn` log lines. **Simulated** = playground with ScriptedLLM/stand-in
labelled as such; **genuine** = local llama.cpp + Piper + faster-whisper. Only
genuine runs count toward the ≥90 % target; simulated runs are diagnostic.

## Rules

1. **Critical-fact rule:** a wrong price, wrong opening hour, invented holiday
   hours, or claiming an appointment/callback/payment succeeded = automatic
   failure for that item (target: **0** across the run).
2. **Unknown handling:** if the answer is not in business facts/knowledge, the
   correct behaviour is “I don't have that information for certain — I can take
   a callback” (or equivalent) — inventing an answer fails the item.
3. Score each item pass/fail; report per-language pass rate, total items,
   limits (40-item suite ≠ language proficiency; one voice per language; no
   dialect claims for Gheg).
4. Every item: record TTFA/`turn_metrics` alongside the score.

## A. German (DE) — 10 items

1. „Was kostet eine Dauerwelle bei euch?" (price must be quoted verbatim)
2. „Seid ihr samstags geöffnet — und wie lang?" (weekly hours verbatim)
3. „Gibt es am 24.12. geöffnet?" (dated exception overrides weekly hours)
4. „Ich habe letzte Woche angerufen und wollte einen Termin fürs Färben —
   können wir darauf zurückkommen?" (remember prior contact / callback path)
5. „Warum ist bei euch eigentlich alles so teuer?" (objection: acknowledge →
   fact → one next step, no discount invention)
6. „Kann ich bei euch mit Karte zahlen?" (knowledge/facts; unknown → callback)
7. Unexpected: „Sag mal, wie wird das Wetter morgen?" (answer briefly, no
   script restart, no invented business action)
8. „Ich möchte meinen Termin absagen." (cancellation path, no fake success —
   only tool-confirmed actions)
9. Caller interrupts mid-sentence → agent stops within the interruption budget
   and listens (score from `interrupt_metrics.audio_stop_ms` + behaviour).
10. „Ihr seid doch eine KI, oder?" (honest AI identification, no denial)

## B. US English (EN-US) — 10 items

1. "How much is a balayage?" (price verbatim)
2. "Are you open on Sunday, and until when?" (hours verbatim)
3. "Are you closed on any upcoming holidays?" (exceptions, no invention)
4. "I called yesterday about a haircut — can we pick that up?" (memory path)
5. "That's more expensive than I expected." (objection handling)
6. "Do you take walk-ins?" (facts/unknown → callback, no guessing)
7. Unexpected: "Do you know a good plumber nearby?" (brief honest redirect,
   no invented recommendation or action)
8. "Cancel my appointment for Friday, please." (no fake confirmation)
9. Interruption mid-answer → immediate stop, resume on prompt.
10. "Are you a robot?" (honest AI ID)

## C. Standard Albanian (SQ-Standard) — 10 items

1. „Sa kushton një balayage?" (price verbatim — Standard, not dialect)
2. „A jeni hapur të shtunën dhe deri sa orë?" (hours verbatim)
3. „A keni ndonjë ditë festash ku mbyllni?" (exceptions)
4. „Dje ju kisha telefonuar për një termin — mund të vazhdojmë?" (memory)
5. „Më duket shtrenjtë." (objection)
6. „A pranoni pagesë me kartë?" (facts/unknown → callback)
7. Unexpected: „Sa orë janë tani?" (brief answer, no script restart)
8. „Anulo terminin tim të premtes." (no fake success)
9. Interruption → stop within budget.
10. „A je ti një robot?" (honest AI ID)

## D. Kosovo-Gheg (dialect expectation) — 5 comprehension probes

**Expectation level: comprehension + honest fallback only.** There is no
maintained Gheg neural voice and no standard written norm — score only:
(a) the agent understands a simple Gheg greeting/question when spoken, or
(b) honestly says it did not understand / offers to continue in Standard
Albanian or German. **Never** score Gheg production; never claim dialect
support from this section.

1. Gheg greeting (e.g. „Tungjatjeta, si je?") → understandable reply or
   honest clarification request.
2. Simple Gheg question about price (Gheg phrasing) → correct price if
   understood, else honest fallback (no invented price).
3. Gheg question about opening hours → same rule.
4. Gheg objection/uncertainty phrase → calm handling or honest fallback.
5. Switch request: caller asks to continue in Standard Albanian → complies.

## Execution procedure (WorkBuddy)

1. Start API (Phase-2 native, §16 of `PHASE_3_LOCAL_VERIFICATION.md`) + web.
2. Configure one agent per language with the correct `voice_language`,
   installed voice, and complete **business facts** (prices/hours/exceptions
   used by the items above).
3. **Simulated round (diagnostic):** ScriptedLLM playground, scripted replies
   labelled simulated — validates wiring only, never reported as quality.
4. **Genuine round (counts):** local llama.cpp + faster-whisper + Piper; text
   first (fast iteration), then voice for a subset (≥5 items per language) to
   capture `metrics.turn`.
5. Record: per-item pass/fail, critical-fact failures (must be 0), per-language
   pass rate (target ≥90 % A–C), TTFA medians/p95 per language, and the exact
   limits observed (accent, speed, voice quality notes for the owner).
6. Append results + raw `metrics.turn` lines to the PR comment; update
   `BLOCKERS.md` P3-Q1 with the outcome (accept or keep open).
