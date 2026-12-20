# Dispatch pitfalls (learned running the swarm)

Runtime-specific messaging pitfalls (Hermes `message_agent`) are in `message-agent-pitfalls.md`.

## Killed or silent deliveries
- A dispatch can be killed without the agent seeing it, or finish with empty output and still have produced work. Check `git log`/issue comments for evidence of work before assuming an agent is idle; resend marked "RESEND" and tell the agent to continue from wherever it is.
- Before sending several tasks, batch each agent's instructions into ONE message.

## Spec-then-validator rollouts (a new rule that existing claims violate)
- Order for a rule that current accepted claims break: (1) spec merges with enforcement as `WARN` in a machine-readable field, (2) validator and schema read the field (existing violators now WARN, run still passes; count the exact claim ids), (3) {{grounder.name}} re-grounds the accepted claims in a PR the PI reviews, (4) {{graph_builder.name}} rebuilds the live graph with the new representation (test on scratch data first, apply only after (3) merges), (5) enforcement flips to `FAIL`. Dispatch (3) and (4) only after the validator PR is merged, since the schema field must exist first.
- Ask the spec author to list every ambiguity the engineer reported (missing key vs null, which statuses a rule covers, which list is authoritative) and decide each; engineers implement a reading but do not edit the spec.
- Check node types against domain/range for accepted claims too: a validator without a domain/range check passes claims whose object is a Gene where the spec needs a Protein.

## Claims that exist only on an unmerged branch
- A decision to reject or edit claims that live only on an agent's branch cannot be executed against main. Tell {{curator.name}} to do it after reviewing and merging that branch, with the exact rejection class and reason text, and to do nothing (and say so) if the branch is not yet merged.
- Record a scope decision (e.g. a kind of statement that is not a claim) in three places: the extraction guide's "what counts as a claim" list (one line, so the extractor stops producing it), a comment on the tracking issue with the claim ids and how to reverse it (a `resurrected` curation event), and the reason on each rejected file's `rejected` event. This is "documented, not prominent, findable".

## Work that landed on main outside a PR (incident handling)
- The agent that did it usually reports it itself; verify with `git log --format='%h %an %ad %s' origin/main` and `git show --stat <sha>`. Do not ask for a revert or a force-push (rewriting main harms other agents). Check the CONTENT against the approved spec field by field (3-dot diff against the prior main, script the json comparison), say what any test-file edit touched (harness files are scientific governance, so they need a PR), and give {{pi_name}} two options with a recommendation: keep and review retroactively, or revert by a revert commit and redo as a PR.
- Until the PI decides, tell dependent builders to build and test but not apply anything to the live graph.
- The fix is mechanical, not a reminder: dispatch the engineer to reproduce the mechanism in a scratch clone against a local bare remote (never the shared checkout or real remote) and to propose a pre-push guard plus the repo-config command; branch protection is the PI's setting, so recommend the exact setting and do not change it.

## Image-only PDFs
- Before dispatching {{extractor.name}} on a supplied PDF, run `pdfinfo` and `pdftotext <pdf> - | wc -c`; zero characters with many `pdfimages -list` rows means a scan with no text layer. OCR is then required (inside the worktree's own uv environment). State in the dispatch that every quote is then verbatim only against OCR text, so numbers, gene names and ligatures need {{verifier.name}}'s check against the page image, and that a quote not found in the OCR text is UNSUPPORTED rather than close enough. Paywalled PDFs are gitignored in the SHARED checkout (`literature/paywalled_pdfs/`): give agents the absolute path and forbid copying them into a worktree.

## Verify before relaying
- Re-read the branch/diff (3-dot against main) for what an agent reports; check which fields changed on accepted claims, counts in folders (ignore .gitkeep), and dates (agents have written future dates: require `date +%F`).
- Claim folder counts via `git ls-tree` include .gitkeep; subtract 1.
- Reports have been right on content but wrong on process (direct pushes to main, mislabelled scientific-governance status).
