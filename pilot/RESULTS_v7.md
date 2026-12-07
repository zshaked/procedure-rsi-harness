# Results — v7: operator questions on top of the archive, and three side checks (2026-11-22)

Part 1 is the pre-registered live test (`PREREG_v7.md`). Parts 2–4 are exploratory: no model calls, not
pre-registered.

## 1. Do operator questions fix the tail the archive leaves?

v6 left archive-written procedures at 0.979 on fresh mail but 0.91 when each hidden rule counts equally. v7 gave
the same setup an operator. 12 new Haiku runs; all valid. Controls are v6 arms A and B, run earlier the same day.

| Arm | Past cases | Operator questions | Extra |
|---|---|---|---|
| A (v6) | 1,600 | 0 | — |
| B (v6) | 1,600 | 0 | reviewer tool |
| AQ | 1,600 | 15 | — |
| AQT | 1,600 | 15 | `uncertain.py`: the unlabeled requests the archive model is least sure about |

| | A | B | AQ | AQT |
|---|---|---|---|---|
| Accuracy by hidden rule (primary) | 0.914 | 0.906 | 0.941 | 0.932 |
| — Q1 / Q2 / Q3 | 0.912 / 0.997 / 0.834 | 0.952 / 0.925 / 0.841 | 0.965 / 0.998 / 0.860 | 0.902 / 0.997 / 0.896 |
| Overall fresh accuracy | 0.979 | 0.979 | 0.978 | 0.976 |
| Questions asked, of 90 available | — | — | 42 | 73 |
| Questions that exposed a mistake | — | — | 14 (33%) | 11 (15%) |

Differences in by-rule accuracy, points, 95% interval from six pairs: AQ − A **+2.7** (−2.2 to +7.6);
AQT − AQ **−0.9** (−5.7 to +3.8).

### Readings fixed in advance

- **Questions fix the tail: not shown.** +2.7 points against a bar of +3, with an interval that includes zero.
  The direction is positive in all three policies and overall accuracy did not move.
- **The list helps aim the questions: no.** AQT is below AQ on average and in two of three policies.

### What happened

- **The questions moved which rules were right, not how many.** Misses over six runs and 12,000 fresh emails:

  | Rule | A | AQ | AQT |
  |---|---|---|---|
  | Pending settlement reported or not (two rules together) | 78 | 39 | 73 |
  | Legal hold | 13 | 8 | 0 |
  | Future as-of date | 24 | 12 | 0 |
  | Large position | 40 | 58 | 51 |
  | Sender domain | 49 | 96 | 96 |
  | No entitlement on file | 34 | 34 | 34 |
  | All rules | 258 | 263 | 288 |

- **One answer was over-generalised.** In Q1 an unregistered sender domain goes to authorisation even when the
  account name is ambiguous. Three of four v6 archive runs found that in the archive. All four v7 Q1 runs missed it
  (48 misses each). Each had asked the operator about an ambiguous-account case with a good domain and been told
  that asking for clarification was right. Two changed their rule because of that answer; the other two took it as
  confirmation. Four runs against four is thin, so read this as the likely mechanism, not a measured effect.
- **The same kind of answer led to three different rules.** The desk reports a pending settlement only above a
  size. Two Q3 runs asked only about large ones and concluded "always include". Two got "include" for a large one
  and "leave out" for a small one: one inferred the threshold, the other switched pending off.
- **The runs under-used the budget** (AQ: 5 to 11 of 15) and stopped once their procedure agreed with most of the
  archive. Rules nobody asked about stayed wrong.
- **The list aimed at the wrong thing.** It shows where the *archive model* is unsure. It does over-represent the
  rare rules (large positions 8x, opt-out 7–10x), but the written procedure was usually already right there, so
  only 15% of those questions exposed a mistake. Uncertainty sampling improved the model offline (v5, section 5.4);
  it did not transfer to the LLM that writes the procedure. Section 5.2 of the v5 results suggests the better
  signal for the proposer: cases where the model *confidently disagrees* with the procedure. Not tested.

### Deviations

Six of twelve runs included `oracle.py` or `uncertain.py` in an early bulk `cat`; the permission layer blocked each
and the runs were kept, as pre-registered. Five runs wasted one or two questions on their own typing errors. Two
runs created a one-off scheduled reminder by accident. The operator's answers were wrong in 5 of 115 questions
(4.3%), as designed. The 12 runs used about 3.0 million Haiku tokens.

## 2. Is the remaining tail in the mail a checker would send to a person?

`route_tail.py`. The 24 archive-arm procedures of v6 and v7, each on the 2,000 unlabeled requests of its sandbox,
checked by the archive model trained on the same 1,600 replies.

| Send to a person when the archive model… | Mail sent to a person | Procedure's mistakes in that mail | Accuracy on the rest |
|---|---|---|---|
| (nothing; procedure alone) | 0% | — | 0.977 |
| disagrees with the procedure | 3.6% | 79% | 0.995 |
| disagrees, or is under 0.7 confident | 11.7% | 95% | 0.999 |

The tail does not have to be fixed by the proposer. Most of what the procedure still gets wrong sits where the
checker disagrees or is unsure, and that mail can go to a person.

## 3. Would a learned latent of the tool calls help?

`latent_probe.py`. Two questions, both on Q1–Q3.

**Can a learned representation of the raw tool results replace derived facts?** A model trained on archived
replies, by what it is given:

| Representation of an email and its tool results | Decision accuracy, 1,600 replies | 4,000 replies | By rule, 1,600 |
|---|---|---|---|
| Derived facts (tool results joined to each other and to the email; what a procedure computes) | 0.976 | 0.990 | 0.914 |
| Raw tool results, flattened, no joins | 0.813 | 0.832 | 0.686 |
| 64-d latent learned from raw results, unsupervised (SVD) | 0.796 | 0.831 | 0.630 |
| 64-d latent learned from raw results, supervised (network hidden layer) | 0.719 | 0.730 | 0.631 |
| Email text only | 0.505 | 0.517 | 0.366 |

The signal is in the joins: is this sender entitled to this account today, what is the ledger total up to this
date, how far is the stated figure from it. The learned latents did not find them, and 2.5 times more data did
not close the gap.

**Does a latent space expose failure modes?** Take the six weak procedures of v6 arm H25, collect the fresh emails
each gets wrong (130 to 360), cluster them, and compare clusters with the hidden rule behind each mistake
(1.0 = clusters are the rules):

| Grouping of a procedure's mistakes | Agreement with hidden rules (AMI) | Purity |
|---|---|---|
| By (procedure's decision → operator's decision). No learning; `harness.py` already prints this | 0.75 | 0.80 |
| Clusters in derived-fact space | 0.49 | 0.71 |
| Clusters in supervised latent | 0.41 | 0.67 |
| Clusters in raw tool-result space | 0.34 | 0.60 |
| Clusters in unsupervised latent | 0.33 | 0.61 |
| Clusters in text space | 0.06 | 0.50 |

A confusion table beats every embedding. Limits: these latents are simple (SVD, a two-layer network on 30 numbers)
and the task is a short decision over system lookups. Long free-form agent trajectories are a different case and
were not tested.

## 4. A harder public benchmark: what its published builds show

`hyper_tau_public_builds.py`, reading only files shipped in the public repository of tau-tau-bench /
"hyper-tau-bench" (Shi et al., arXiv 2609.04611), cloned 2026-11-22. The task: a coding agent builds a
customer-service agent from a business's records and a client it can question; the built agent is scored on
held-out cases. The repository ships one build per task from the six maintainer baselines.

| | Builds | Held-out cases passed | Messages to the client per build |
|---|---|---|---|
| All | 53 | 1,063 of 3,365 (31.6%) | 0.81 |
| Banking | 35 | 95 of 1,445 (6.6%) | 0.43 |
| Airline | 6 | 206 of 402 (51.2%) | 1.17 |
| Retail | 6 | 507 of 804 (63.1%) | 2.33 |
| Telecom | 6 | 255 of 714 (35.7%) | 1.17 |

- 30 of the 53 builds never messaged the client. 43 messages in total; the most in one build is 4.
- Builds with 0 / 1 / 2 / 3+ messages passed 21% / 31% / 33% / 62% of their cases. Not causal: the builds that
  asked more were mostly outside banking.
- Each task has 19 to 134 held-out cases (median 64), and tasks vary on labelled axes (evidence depth, whether the
  client holds part of the requirements, API defects, inherited code), so failures can be read off by axis.
- Leaderboard files in the repository: best maintainer baseline 23.9 (27.6 under the corrected scorer), expert
  reference 82.2, and one outside entry at 52.2 (merged 2026-11-19).
- Needs Docker and OpenAI and OpenRouter keys. It was not run here.

The two failures the published builds show are the two levers v3–v6 measured on the pilot: how much of the
records gets used, and whether the people who hold the rules get asked.

## Files

`PREREG_v7.md`, `v7_build.py`, `oracle_backend3.py`, `reviewer_backend.py` (`uncertain`), `prompts/v7_*.txt`,
`v6_eval.py --all $PILOT_RUNS/v7 v7_runs.json`, `v7_report.py`, `results/v7_runs.json`, `results/v7_summary.json`,
`results/arms_v7/`, `results/oracle_logs_v7/`, `results/uncertain_logs_v7/`, `route_tail.py`,
`results/route_tail.json`, `latent_probe.py`, `results/latent_probe_Q*.json`, `hyper_tau_public_builds.py`.
