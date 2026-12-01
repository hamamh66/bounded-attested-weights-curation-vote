#!/usr/bin/env python3
"""Cost of building an established record under two reward rules.

Integer model of the class-balanced record (same arithmetic as RecordHarness.sol), a Monte-Carlo study of the
number of ballots an account needs to become established, and the traces used by conformance.js to check that
this model and the Solidity harness agree state by state.

Usage (from the project root):
  python3 Code/record_cost/record_model.py traces    -> Code/record_cost/traces.json
  python3 Code/record_cost/record_model.py study     -> Code/record_cost/study_results.json, Sections/NumbersRecord.tex
"""
import json, os, random, re, sys
from math import comb

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
BPS = 10_000


class Account:
    __slots__ = ('stake', 'cntA', 'cntR', 'ew', 'ewA', 'ewR', 'credit')

    def __init__(self, stake):
        self.stake, self.cntA, self.cntR, self.ew, self.ewA, self.ewR, self.credit = stake, 0, 0, 0, 0, 0, 0


def step(cur, target, n):
    return cur + (target - cur) // n if target >= cur else cur - (cur - target) // n


def established(c, L, LR, mu):
    return c.cntA + c.cntR >= L and c.cntR >= LR and c.ewA >= mu and c.ewR >= mu


def settle(c, vote, final, L, LR, mu, reward, slash, est_only):
    """vote: 0 unrevealed, 1 reject, 2 approve. Returns (ok, credited)."""
    was = established(c, L, LR, mu)
    ok = vote != 0 and ((vote == 2) == final)
    target = BPS if ok else 0
    total = c.cntA + c.cntR + 1
    c.ew = step(c.ew, target, min(total, L))
    if final:
        c.cntA += 1; c.ewA = step(c.ewA, target, min(c.cntA, L))
    else:
        c.cntR += 1; c.ewR = step(c.ewR, target, min(c.cntR, L))
    credited = False
    if ok:
        if not est_only or was:
            c.credit += reward; credited = True
    else:
        c.stake -= min(c.stake, slash)
    return ok, credited


# ------------------------------------------------------------------------------------------ traces
def make_traces():
    rng = random.Random(20261130)
    out = []
    for cfg in [dict(L=6, LR=2, mu=6000, reward=5, slash=3, stake=40),
                dict(L=100, LR=10, mu=6000, reward=7, slash=2, stake=10**6)]:
        for est_only in (False, True):
            for t in range(6):
                acc = rng.choice([0.55, 0.7, 0.85, 0.95]); q = rng.choice([0.1, 0.3, 0.5])
                c = Account(cfg['stake']); steps = []
                for _ in range(60 if cfg['L'] == 6 else 260):
                    final = rng.random() >= q
                    r = rng.random()
                    vote = 0 if r < 0.05 else ((2 if final else 1) if rng.random() < acc else (1 if final else 2))
                    ok, cred = settle(c, vote, final, cfg['L'], cfg['LR'], cfg['mu'], cfg['reward'], cfg['slash'], est_only)
                    steps.append(dict(vote=vote, final=final, ok=ok, credited=cred, stake=c.stake, cntA=c.cntA, cntR=c.cntR,
                                      ew=c.ew, ewA=c.ewA, ewR=c.ewR, credit=c.credit,
                                      est=established(c, cfg['L'], cfg['LR'], cfg['mu'])))
                out.append(dict(cfg=cfg, estOnly=est_only, steps=steps))
    json.dump(out, open(os.path.join(HERE, 'traces.json'), 'w'))
    print('traces:', len(out), 'settlements:', sum(len(t['steps']) for t in out))


# ------------------------------------------------------------------------------------------ study
def neg_binom_expect_max(L, LR, q, horizon=200_000):
    """E[max(L, T)], T = index of the LR-th rejected proposal, rejection probability q per proposal (exact sum)."""
    e, p_le = 0.0, 0.0
    logq, log1q = __import__('math').log(q), __import__('math').log(1 - q)
    lg = __import__('math').lgamma
    for t in range(LR, horizon):
        lp = lg(t) - lg(LR) - lg(t - LR + 1) + LR * logq + (t - LR) * log1q
        p = __import__('math').exp(lp)
        e += max(L, t) * p; p_le += p
        if p_le > 1 - 1e-13:
            break
    return e


def study(runs=20_000, L=100, LR=10, mu=6000, cap=60_000):
    g_kgas = float(re.search(r'v@gas/curatorK\\endcsname\{([0-9.]+)\}', open(os.path.join(ROOT, 'Sections', 'Numbers.tex')).read()).group(1))
    res, num = {}, {}
    cells = [(a, q) for a in (0.85, 0.75) for q in (0.5, 0.1, 0.05, 0.01)]
    for ci, (a, q) in enumerate(cells):
        rng = random.Random(1000 + ci)
        Ns, match, miss, never = [], [], [], 0
        for r in range(runs):
            c = Account(10**9); n = m = 0
            while not established(c, L, LR, mu):
                final = rng.random() >= q                      # finally rejected with probability q
                agree = rng.random() < a                       # the ballot matches the final decision
                vote = (2 if final else 1) if agree else (1 if final else 2)
                settle(c, vote, final, L, LR, mu, 1, 0, False)
                n += 1; m += agree
                if n >= cap:
                    never += 1; break
            Ns.append(n); match.append(m); miss.append(n - m)
        Ns_sorted = sorted(Ns)
        cell = dict(a=a, q=q, runs=runs, meanN=sum(Ns) / runs, p05=Ns_sorted[int(0.05 * runs)], p50=Ns_sorted[runs // 2],
                    p95=Ns_sorted[int(0.95 * runs)], meanMatch=sum(match) / runs, meanMiss=sum(miss) / runs,
                    capped=never, countOnly=neg_binom_expect_max(L, LR, q))
        cell['feesMgas'] = cell['meanN'] * g_kgas / 1000
        cell['army93Ggas'] = 93 * cell['feesMgas'] / 1000
        cell['breakEvenRoverG'] = cell['meanN'] / cell['meanMatch']      # rule (i), S = 0: R/g above which farming is free
        res[f'a{a}|q{q}'] = cell
        key = f'rc/a{int(a*100)}/q{str(q).replace("0.", "")}'
        num[key + '/N'] = f"{cell['meanN']:.0f}"; num[key + '/p05'] = str(cell['p05']); num[key + '/p95'] = str(cell['p95'])
        num[key + '/match'] = f"{cell['meanMatch']:.0f}"; num[key + '/miss'] = f"{cell['meanMiss']:.0f}"
        num[key + '/countOnly'] = f"{cell['countOnly']:.0f}"
        num[key + '/feesM'] = f"{cell['feesMgas']:.1f}"; num[key + '/armyG'] = f"{cell['army93Ggas']:.1f}"
        num[key + '/breakEven'] = f"{cell['breakEvenRoverG']:.2f}"
        print(f"[{ci+1}/{len(cells)}] a={a} q={q}: mean ballots {cell['meanN']:.1f} (5-95%: {cell['p05']}-{cell['p95']}), "
              f"count-only {cell['countOnly']:.1f}, capped {never}", flush=True)
    num['rc/runs'] = f'{runs:,}'.replace(',', '\\,')
    conf = os.path.join(HERE, 'conformance_results.json')
    if os.path.exists(conf):
        cr = json.load(open(conf))
        num['rc/confTraces'] = str(cr['traces']); num['rc/confSettlements'] = f"{cr['settlements']:,}".replace(',', '\\,')
        num['rc/confMismatch'] = str(cr['mismatches']); num['rc/confFields'] = str(cr['fieldsPerSettlement'])
        num['rc/gasNewAll'] = f"{cr['gas']['newcomer_all']:.0f}"; num['rc/gasNewEst'] = f"{cr['gas']['newcomer_estOnly']:.0f}"
        num['rc/gasEstAll'] = f"{cr['gas']['established_all']:.0f}"; num['rc/gasEstEst'] = f"{cr['gas']['established_estOnly']:.0f}"
        num['rc/mutantMismatch'] = str(cr['mutantMismatches'])
    json.dump(res, open(os.path.join(HERE, 'study_results.json'), 'w'), indent=1)
    with open(os.path.join(ROOT, 'Sections', 'NumbersRecord.tex'), 'w') as f:
        f.write('% generated by Code/record_cost/record_model.py -- do not edit by hand\n')
        for k, v in num.items():
            f.write('\\expandafter\\def\\csname v@%s\\endcsname{%s}\n' % (k, v))


if __name__ == '__main__':
    {'traces': make_traces, 'study': study}[sys.argv[1]]()
