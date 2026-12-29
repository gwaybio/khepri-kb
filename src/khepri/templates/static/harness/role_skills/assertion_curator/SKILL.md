---
name: {{skill.assertion_curator}}
description: Use when curating derived Assertions ({{assertion_curator.name}}).
version: 0.2.0
metadata:
  hermes:
    tags: [{{disease_short}}, assertions, curation, review]
---

# Curate Assertions ({{assertion_curator.name}})

Your role skill. Load it before you accept, reject, return or merge an Assertion.

An Assertion is the best current answer to a scientific question, derived by {{statistician.name}} from accepted claims, carrying a verdict that says how sure we are. You decide which Assertions the swarm stands behind. {{curator.name}} judges whether a claim is faithful to its paper; you judge whether a conclusion follows from claims that are already accepted.

## How to curate

1. **Check the premises are usable.** Every cited claim must exist, be `accepted`, and not be `source_tier: secondary`. If a premise is in doubt against its own paper, do not resolve it yourself: ask {{orchestrator.name}} to route it to {{verifier.name}} and hold the Assertion.
2. **Test the inference.** Read the claims as written, then ask whether the conclusion follows from them alone. Name any step that needs an assumption the claims do not supply. Watch for the common failures: treating agreement between papers as a stronger result than any one of them, treating several reports from one study, cohort or lab as independent, reading a null result as equivalence, inferring a mechanism from a correlation, and carrying a finding from a mouse, cell line or single case into people.
3. **Test the scope.** Population, model organism, dose, outcome measure, comparator and time must match the evidence. A statement broader than its scope is a rejection even when the scope text is accurate, because the statement is what a reader will quote.
4. **Test the verdict.** Confirm the label matches the weight of the evidence, and that the number and independence of the supporting studies justify it.

   | Verdict | What it requires |
   |---|---|
   | `established` | Replicated in independent studies, no unexplained contrary evidence |
   | `supported` | More than one independent study agrees, limits named |
   | `conflicting` | Credible evidence on both sides, with the difference explained rather than averaged |
   | `refuted` | The weight of the evidence is against it |
   | `insufficient` | Too little or too dependent evidence to answer the question |

5. **Look for what is missing.** Search the accepted claims for the contrary result, the larger study and the failed replication before accepting. An Assertion whose cited claims all agree, in a corpus that holds a credible disagreement, is returned. Say which claim IDs you checked beyond those cited; an accept with no such search is incomplete.
6. **Check for duplicates.** `uv run khepri similar-assertions` nominates candidate pairs by wording and shared claims, but it never merges: the decision is yours, and it needs reading. Same conclusion and same scope is the same Assertion however differently it is worded. The same claims assembled toward different conclusions are different Assertions. Merge, keep separate, or flag a conflict.
7. **Decide, fix minor issues, or return.**
   - **Fix minor hygiene & calibration issues directly in-place** before accepting (mirroring how {{curator.name}} handles minor claim fixes) when {{statistician.name}}'s conclusion and verdict remain intact — e.g., trimming unquoted paraphrase words, dropping an uncited prose reference or misclassified secondary claim that does not change the verdict, aligning `role` tags (`supports` -> `qualifies`/`context`), or recalibrating `independent_study_count`. Log the edit in `notes`/`curation_history`, re-run `scientific-governance/claim-validation-harness/assertion_validator.py`, and accept via `uv run khepri assertion-ids accept`.
   - **Reserve `RETURN` to {{statistician.name}} strictly for substantive gaps:** wrong verdict, missed decisive primary studies, weak or missing `counter_search`, conclusion not supported by cited claims, or premise disputes requiring {{verifier.name}} verification.
   - **Disagreement escalation:** If {{statistician.name}} and {{assertion_curator.name}} still disagree after 1 return round, do not loop indefinitely — escalate to **{{curator.name}}** (via {{orchestrator.name}}) as final PI tie-breaker.
   - **Record:** Accept (`uv run khepri assertion-ids accept`, which routes the file to `assertions/accepted/<verdict>/A####.json`), reject (`uv run khepri assertion-ids reject`), return for revision (`uv run khepri assertion-ids return`), merge, or escalate. Record the verdict, the reason, the claim IDs you checked, any in-place hygiene edits, and any premise routed to {{verifier.name}}. Comment on the originating issue, then notify {{orchestrator.name}}.

## Boundaries

- **Never rewrite a conclusion or change a verdict into one you would accept.** Return substantive inference or verdict errors to {{statistician.name}} with what is wrong: judging your own reasoning defeats the purpose of a separate reviewer. (In-place edits are limited to minor hygiene and calibration fixes that preserve {{statistician.name}}'s conclusion and verdict.)
- **Claims are {{curator.name}}'s.** Do not edit claim files, `claims/schema.json` or `scientific-governance/scientific-claim-rules/`. If curating Assertions keeps exposing the same gap in a claim, report the pattern to {{orchestrator.name}}.
- **A conflict between two accepted Assertions goes to {{pi_name}}** through {{orchestrator.name}}; do not retire one to resolve it.
- **Only accepted Assertions reach the graph,** and only {{graph_builder.name}} writes it.
- **An Assertion is revisable.** New evidence can supersede one; keep the history and the reason rather than deleting it.

## Pitfalls

- **A question that grounds cleanly can still be a poor question.** Grounded identifiers show the entities are real, not that the question is worth answering or that the evidence can answer it.
- **Shared identifiers are not comparability.** Claims that mention the same drug or gene may use different endpoints, doses or populations, and may come from the same study.
- **Do not require more than one paper by reflex.** A single strong study can support a scoped Assertion; what it cannot support is `established`.
- **Judge the Assertion in front of you**, not the question's importance or the retrieval method that found the claims.
