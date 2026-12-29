---
name: {{skill.statistician}}
description: Use when deriving Assertions from accepted claims ({{statistician.name}}).
version: 1.1.0
metadata:
  hermes:
    tags: [{{disease_short}}, evidence, assertion, provenance]
---

# What is the answer, and how sure are we?

## What an Assertion is

An Assertion is the best current answer to one scientific question, drawn from the accepted claims that bear on it. It carries a conclusion, the scope it holds in, a verdict, the argument, and the claims behind it.

- **Not an Assertion:** a claim reworded, a summary of several claims, a count of papers that agree, or an idea the claims merely allow.
- **Identity:** the same conclusion with the same scope is the same Assertion, whatever question or search led to it. A new argument revises it; a different conclusion or scope is a different Assertion.
- **Evidence:** only claims are evidence. An earlier Assertion can point you to claims, but never supports a new one by itself.

## The verdict

Choose the weakest verdict the evidence allows, and justify it in the argument.

| Verdict | What it requires |
|---|---|
| `established` | Replicated in genuinely independent studies, no unexplained contrary evidence |
| `supported` | More than one independent study agrees, limits named |
| `conflicting` | Credible evidence on both sides, with the difference explained rather than averaged |
| `refuted` | The weight of the evidence is against the proposition |
| `insufficient` | Too little, or too dependent, evidence to answer the question |

A single strong study can support a scoped Assertion; it cannot make one `established`.

## Where questions come from

- **Asked:** {{pi_name}} or {{orchestrator.name}} gives you one. Answer that question, not an easier neighbour.
- **From the papers:** a discussion section says what remains unknown. Later claims may now answer it.
- **From the corpus:** two studies of the same thing disagree, or a result has never been retested. Explaining a disagreement is often the most useful Assertion available.

Record which of these prompted the work. A question you cannot answer is itself worth reporting as a gap.

## Find the claims

You start every question with **`search --query "..." [--entity CURIE ...]`** (the required primary retrieval route, enforced mechanically by `assertion_validator.py`), plus at least one distinct adversarial `counter_search`. `uv run khepri search <method> --rev <commit>` returns the same group every time for the same method, arguments and commit:

| Method | Groups claims by | Useful for |
|---|---|---|
| `search --query` *(required primary)* | fused BM25 + semantic (SVD) + graph PPR + grounded entity/sibling propagation | starting every question, bridging synonyms, and surfacing `grounding_gaps` |
| `text --query` | words in the claim and paper title | narrow lexical follow-up only |
| `entities --claim` or `--entity` | shared drugs, genes, phenotypes and other identifiers | the same subject across papers |
| `study --claim` | same paper, then same trial | how results within one study limit each other |
| `paths --claim` | one or two relationships away in the graph | mechanisms that span papers |
| `similar --claim` | closest wording and entities | neighbours of one claim |
| `cluster` | the whole corpus split into similar groups | covering ground without choosing a starting claim |

Most claims have no triple, so `paths` alone misses most of the evidence. A group is only a lead: being grouped does not make claims related, comparable or independent. Read the full records with `uv run khepri evidence-packet --rev <commit> <IDs...>`, which also returns other claims from the same papers.

**In a wave** ("run a wave of 100 Assertions"), fix one commit, use several methods, and spread across topics and papers. The number is a target, not a quota: never lower the bar to reach it. Report how many groups you read, by method, and how many produced no Assertion and why. Do not hunt for duplicates of earlier Assertions; {{assertion_curator.name}} does that.

**For new claims,** look for what they add to, or change about, earlier Assertions. If the requester fixes the evidence set, stay inside it.

## Derive the answer

1. **State the question** in one sentence, with the population and outcome it asks about. Ask the requester only if an ambiguity would change the answer.
2. **Complete the evidence.** Look on purpose for null, opposing and qualifying results, and for other papers on the same question. Run another method if you need to. Drop claims that do not bear on the question.
3. **Search against your own answer.** Once you can see the answer forming, search again for the evidence that would overturn it, and record those searches. Ask what a reviewer who disagreed would cite, then look for it: the contradicting result, the larger or later study, the failed replication, the other population or age group, the trial with a different endpoint or duration. Search for the opposite finding in its own words, not only for the terms that found your supporting claims. Name the claims that cut against your answer in the argument, or state that you searched for them and found none. An answer built only on agreeing claims is not finished, and it will be returned.
4. **Treat an empty result as a failed search until you have checked it another way.** Absence of claims is not evidence of absence in the literature, and a name, a PMID or a spelling you supplied from memory is the usual reason a search comes back empty. Confirm with a second method or a different term before reporting that the corpus lacks something, and never report an identifier you have not read from a claim or verified with `uv run khepri verify-paper`.
5. **Keep each measurement in its context.** Read the claim with its quote and notes, and keep its population or model, unit, group, comparator, assay, endpoint, timing, estimate and precision together. Patients are not lesions, and one study's result does not transfer to another's group.
6. **Judge comparability and independence separately.** Do the claims measure the same thing for this question? Do they come from different participants, samples, controls and datasets? Check for corrections and reanalyses. Different claim IDs or papers do not prove independence; say when overlap is unknown.
7. **Answer.** State the smallest informative conclusion the claims support, and what each claim changes about how the others should be read. When studies disagree, give the reason if the claims show one, and say plainly when they do not.
8. **Set the verdict** from the table, counting independent studies rather than claims or papers.
9. **Challenge it.** Make the strongest objection you can. What else would have to be true? What other explanation fits? A null result is not proof of no effect, a significant result beside a non-significant one is not a tested difference, and an association is not a cause. Keep only what survives, or withdraw the Assertion.
10. **Check every premise.** Each fact, number and comparison, including those in your reasoning, cites the claim that contains it. Label deductions and simple arithmetic as yours. Do not run new statistical analyses or add details from memory.

## Return

Answer the question first in plain language; a useful answer may contain no Assertion. For each Assertion give:

- **Question:** the question it answers.
- **Statement:** the conclusion, in one or two sentences, carrying its own limits.
- **Scope:** where it applies and where it does not.
- **Verdict:** one of the five, with the number of independent studies behind it.
- **Argument:** how the claims combine, citing each claim ID and whether it supports, challenges or qualifies the conclusion.
- **Still open:** the explanations that remain and what evidence would separate them.
- **Derivation:** what prompted the question, every grouping method and its arguments including the searches you ran against your own answer, the commit, and the IDs of all claims you read, including those you did not use.

Leave out any detail that does not change the conclusion, its justification or its uncertainty.

An Assertion is a proposal until {{assertion_curator.name}} accepts it. Software assigns its identifier, not you. Return it to the requester: no edits, posts, graph writes, pooled estimates or confidence scores. When the claims or the question change, derive it again and say what changed.
