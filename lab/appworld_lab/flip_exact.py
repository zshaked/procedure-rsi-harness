"""Exact false-rejection rate of the task-level sign-flip test on the mean
difference, under equal-mean but asymmetric nulls. Independent of Codex's code.
Values in half-solve units. Integer arithmetic for the flip distribution."""
from fractions import Fraction as F
from math import comb
import json, itertools, os

def flip_tail(counts_by_mag, s_obs, upper=True):
    # distribution of sum of sign-flipped magnitudes; counts_by_mag {mag: count}
    dist = {0: 1}
    total = 0
    for mag, c in counts_by_mag.items():
        if mag == 0 or c == 0: continue
        total += c
        nd = {}
        for k in range(c + 1):           # k positive signs
            w = comb(c, k); v = mag * (2 * k - c)
            for s, m in dist.items():
                nd[s + v] = nd.get(s + v, 0) + m * w
        dist = nd
    hit = sum(m for s, m in dist.items() if (s >= s_obs if upper else s <= s_obs))
    return F(hit, 2 ** total)

def multinomial(n, ks):
    out, rem = 1, n
    for k in ks:
        out *= comb(rem, k); rem -= k
    return out

def rate(law, n, alpha=F(1, 20)):
    vals = [v for v in law if v != 0]
    up = lo = F(0)
    for ks in itertools.product(range(n + 1), repeat=len(vals)):
        if sum(ks) > n: continue
        p = F(multinomial(n, ks))
        for v, k in zip(vals, ks): p *= law[v] ** k
        p *= law.get(0, F(1)) ** (n - sum(ks)) if n - sum(ks) else 1
        s = sum(v * k for v, k in zip(vals, ks))
        mags = {}
        for v, k in zip(vals, ks): mags[abs(v)] = mags.get(abs(v), 0) + k
        if flip_tail(mags, s, True) <= alpha: up += p
        if flip_tail(mags, s, False) <= alpha: lo += p
    return float(up), float(lo)

laws = {
 "claude": {1: F(2, 5), -2: F(1, 5), 0: F(2, 5)},
 "cond_indep": {-2: F(10, 110), 0: F(81, 110), 1: F(18, 110), 2: F(1, 110)},
}
res = {}
for name, law in laws.items():
    assert sum(law.values()) == 1 and sum(v * p for v, p in law.items()) == 0
    for n in (35, 70, 140, 280):
        if name == "cond_indep" and n > 70: continue
        u, l = rate(law, n)
        res[f"{name}_n{n}"] = {"reject_candidate_better": u, "reject_candidate_worse": l, "two_sided_at_10pct": u + l}
        print(name, n, f"better {u:.4%}  worse {l:.4%}")
json.dump(res, open(os.path.join(os.environ.get("LAB_RUNS_DIR", "."), "flip_exact.json"), "w"), indent=1)
