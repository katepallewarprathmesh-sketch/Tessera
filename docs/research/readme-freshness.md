# Empirical research: keeping the README true

**Recommendation:** Proceed — make the front page's numbers *checkable* by a tool that recomputes
each one from the report that produced it, and fail `make tests` when the two disagree.

## Alignment

| Principle or goal | Effect | Evidence |
| --- | --- | --- |
| DP-1, every number states its tier | supports | the checker refuses a number whose report is missing, so a claim cannot outlive its evidence |
| DP-5, do not move a documented number without re-measuring | supports | the README becomes a place a stale number is caught rather than written |
| DP-8, no claim a bundle does not back | supports | same rule, applied to the front page instead of the site |
| G-1 / PHY-0 in `docs/project-goals.md` | neutral | the checker measures nothing new; it makes existing measurements reachable from the front page |

**Alternatives considered**

1. **Generate the README's results table from the reports.** Rejected: the README is prose with a
   voice, and a generated table would either lose that or drag the prose into a template.
2. **Rewrite the README by hand and rely on review.** Rejected on evidence: this README has gone
   stale twice in one week (a phase list that stopped at 13/15, an area figure with "no placement,
   no routing" while nine blocks were routed). Hand review did not catch it either time.
3. **Check every number in every document.** Rejected as scope: the docs already carry tiers next to
   their tables, and `docs/RESULTS.md` is reviewed whenever a report changes. The front page is the
   one document that is read without that context.
4. **Do nothing.** Rejected: the front page is the first thing anyone reads, so a stale number there
   is the most expensive stale number in the repository.

## Hypothesis and evidence

**Hypothesis:** if each numerical claim on the front page is named in a table beside the report path
and the expression that produces it, then a checker can recompute all of them from `reports/` in
under a second, and the checked set covers every figure the page quotes — with no false failures on
figures that are current.

**Pass:** the checker resolves every claim it declares, in under 2 s, and the only failures it reports
against the rewritten page are zero.
**Disproved if:** any declared claim cannot be recomputed from a report without re-running a tool, or
the checker needs fuzzy matching to pass.
**Guardrails:** `make tests` stays under 90 s; the checker reads only `reports/*.json` and `docs/`;
no claim is satisfied by a substring that appears in prose by accident (the needle is the formatted
number plus its unit).
**Time limit:** 30 minutes.
**Isolation:** the checker is a new file, `tools/check_readme.py`; nothing else is touched until it
passes.

| Run | Time | Change or variant | Environment and command | Expected | Observed | Exit code | Conclusion |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R1 | 2026-12-29 10:55 UTC | v0 checker, 25 declared claims, against the README as found at `2d5770a` | `python3 tools/check_readme.py`, 0.06 s | the stale claims fail, the current ones pass | **20 of 25 stale**, 5 current. The five that passed were the oldest numbers on the page; everything the phases since 15 produced was missing | 1 | baseline: the page is stale in exactly the places a reader cannot check, and it is stale *downward* — it understates the project |
| R2 | 2026-12-29 11:02 UTC | eleven claims added after reading the reports — the memory bill, the fill lever, the policy mask, the per-digit time, all derived from named rows and fields rather than from sums I first guessed | same command | every derivation reproduces a number a document already quotes | all eleven matched once the fields were named correctly; two of my first guesses (`3,082` cycles and `2.049 mm²` from `phase11_ppa.json`) were wrong sums and were replaced by the rows they come from | 0 | the checker reads the report, not the page — and it caught me guessing twice |
| R3 | 2026-12-29 11:20 UTC | rewritten page, 36 claims, including the eight numbers this pass re-measured | same command, 0.06 s | 36 of 36 | **36 of 36**, and `tests/test_all.py` runs it as one check | 0 | supports the hypothesis |
| R5 | 2026-12-29 12:52 UTC | five claims added when the front page was re-cut to answer questions instead of listing gaps | same command | every new number resolves to a field | **41 of 41**: the store's 512 swept lines, the antenna's 3,513 nets and 3 diodes, and the 4 tiles at €280 all come from reports | 0 | the page can grow and stay checkable |
| R4 | 2026-12-29 11:31 UTC | the same checker under `make tests` | `make readme-check` | same result, and no measurable cost in the suite | 0.06 s against a 50 s suite | 0 | the check is free enough to be a gate |

**One thing the spike found that it was not looking for.** Writing the claim table forced the
97.33 % figure to be traced to a report, and there was no report holding it:
`reports/integer_reference.json` said 97.83 %. Re-running `chip/model/net_int_ref.py` confirmed
97.83 % on all 1,797 digits, so the pages had been quoting an older integer reference for months.
The failure mode is the one this brief was written about — a number nobody could recompute — and it
was found by requiring the recomputation before writing the sentence.

## Decision

- **Tradeoffs:** every number added to the front page now costs one line in the checker. A figure
  that cannot be recomputed from a report cannot be quoted on the page at all — which is the point,
  and it does mean the page can never carry a "nice round number" that no tool produced.
- **Limitations:** the checker proves the number is *in* the page and matches its report. It does not
  prove the sentence around it is true. Prose still needs review.
- **Next step:** `make readme-check`, called from `make tests`.
- **Reconsider if:** the front page grows a claim that is a *range* or a projection rather than a
  measurement, in which case the checker needs an explicit "not measured" form instead of a number.
