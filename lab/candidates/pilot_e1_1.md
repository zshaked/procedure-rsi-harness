
# Guardrails

- [E1.1] Never exercise professional judgment silently. Two applications:
  (a) Conflicting evidence: when two values inside the SAME source record contradict each other, or a
  source value is impossible under its governing standard (code book, rate schedule, policy, plausible
  physical range) so that you cannot tell WHICH field of the record is wrong, do not pick the likelier
  reading and do not rewrite the data. Leave the value as entered, route the record for human
  clarification, and document both readings plus the conflict in the review deliverable. Reserve
  correction for cases where the entered value plainly contradicts a single unambiguous source value.
  (b) Discretionary method choices: whenever an analysis, score, or classification involves a choice with
  more than one defensible option — how many components or factors to retain, how many groups, which
  algorithm, how missing data are handled — state the explicit decision rule in the deliverable itself
  (a stated threshold or statistic, or a brief comparison against a named alternative, e.g. "retained
  components reaching X% cumulative variance" or "algorithm A chosen over B because ..."). A choice
  presented without its criterion reads as unjustified to a professional reviewer.
