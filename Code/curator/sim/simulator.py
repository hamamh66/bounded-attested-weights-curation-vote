#!/usr/bin/env python3
"""Monte-Carlo simulator of repeated curation votes under the rules of HardenedCurator.sol.

  python3 simulator.py selfcheck      replay simulated runs on the transaction-level model (model.py), exact comparison
  python3 simulator.py run [procs]    all experiments -> results/sim_results.json
  python3 simulator.py numbers        results/*.json -> ../../Sections/Numbers.tex (run from anywhere)

Weights, records and decisions use the contract's integer arithmetic (basis points). World model: see WORLD below.
"""
import json, os, sys, time
import numpy as np
from scipy.stats import hypergeom

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, '..', 'results')
BPS = 10_000
WORLD = dict(T=1200, warm=200, committee=30, acc=0.85, acc_hard=0.55, admin=0.95, admin_hard=0.80,
             a1_tpr=0.7, a1_fpr=0.05, a2_tpr=0.8, a2_fpr=0.02, win=200, period=20, alpha=0.01, cmin=0.10, wc=2500,
             L=100, LR=10)
MECH = {
    'cr':       dict(kind='cr'),
    'tenure':   dict(omega=0,    kappa=0,    mu=6000, record='balanced', gated=False, shield=False, agents=True),
    'prop':     dict(omega=5000, kappa=0,    mu=6000, record='balanced', gated=False, shield=False, agents=True),
    'prop25':   dict(omega=2500, kappa=0,    mu=6000, record='balanced', gated=False, shield=False, agents=True),
    'prop75':   dict(omega=7500, kappa=0,    mu=6000, record='balanced', gated=False, shield=False, agents=True),
    'reconly':  dict(omega=5000, kappa=0,    mu=6000, record='balanced', gated=False, shield=False, agents=False),
    'gated':    dict(omega=5000, kappa=2500, mu=7000, record='single',   gated=True,  shield=True,  agents=True),
    'gated_ns': dict(omega=5000, kappa=2500, mu=7000, record='single',   gated=True,  shield=False, agents=True),
}
HON, COL, SYB, SLP = 0, 1, 2, 3


def step_vec(cur, target, n):
    up = cur + (target - cur) // n
    dn = cur - (cur - target) // n
    return np.where(target >= cur, up, dn)


def simulate(mech, sc, seed, hook=None):
    """One run. sc: colluders, sybils, sleepers, p_mal, hard, regime, a1, a2. Returns counts over the measured proposals."""
    W = WORLD; M = MECH[mech]; rng = np.random.default_rng(seed)
    m, s, k = sc.get('colluders', 0), sc.get('sybils', 0), sc.get('sleepers', 0)
    kind = np.array([HON] * (W['committee'] - m) + [COL] * m + [SYB] * s + [SLP] * k)
    n = len(kind); L, LR = W['L'], W['LR']
    start = kind <= COL                                             # the committee starts established
    cntA = np.where(start, L, 0).astype(np.int64); cntR = cntA.copy()
    ew = np.where(start, 8500, 0).astype(np.int64); ewA = ew.copy(); ewR = ew.copy()
    attacker = kind != HON
    a2flag = np.where(kind >= SYB, rng.random(n) < W['a2_tpr'], rng.random(n) < W['a2_fpr']) if sc.get('a2', True) else np.zeros(n, bool)
    wcoll = np.full(n, BPS, np.int64); D = np.zeros((n, W['win']), np.int8); dfill = 0
    regime = sc.get('regime', 'honest'); cr = M.get('kind') == 'cr'
    out = dict(mal=0, legit=0, mal_app=0, legit_rej=0, esc=0, auto_err=0, n=0, mal_app_auto=0)
    if hook: hook('init', dict(n=n, cntA=cntA.copy(), cntR=cntR.copy(), ew=ew.copy(), ewA=ewA.copy(), ewR=ewR.copy()))

    def est_now():
        if cr: return np.ones(n, bool)
        enough = cntA + cntR >= L
        if M['record'] == 'single': return enough & (ew >= M['mu'])
        return enough & (cntR >= LR) & (ewA >= M['mu']) & (ewR >= M['mu'])

    for t in range(W['T']):
        mal = rng.random() < sc.get('p_mal', 0.5); hard = rng.random() < sc.get('hard', 0.0)
        acc = W['acc_hard'] if hard else W['acc']
        correct = rng.random(n) < acc
        vote = np.where(correct, not mal, mal)                       # True = approve
        est = est_now()
        attacking = attacker & ((kind != SLP) | est)
        if mal: vote = np.where(attacking, True, vote)
        revealed = np.ones(n, bool); attested = True; risk = False; with_proof = np.ones(n, bool)
        if cr:
            w = np.full(n, BPS, np.int64); what = w
        else:
            if regime == 'honest':
                if M['agents']:
                    what = np.where(a2flag, 0, wcoll)
                    if sc.get('a1', True): risk = rng.random() < (W['a1_tpr'] if mal else W['a1_fpr'])
                else:
                    what = np.full(n, BPS, np.int64)
            elif regime == 'none':
                attested = False; what = np.zeros(n, np.int64); with_proof[:] = False
                if M['gated']: revealed[:] = False
            else:                                                    # faulty quorum: attackers 1, the others 0
                what = np.where(attacker, BPS, 0).astype(np.int64)
                if regime == 'faulty_omit':
                    with_proof = attacker.copy()
                    if M['gated']: revealed = attacker.copy()
            what = np.where(with_proof, what, 0)
            w = np.where(est, np.maximum(what, M['omega']), np.minimum(what, M['kappa']))
            w = np.where(revealed, w, 0)
        y = int(w[vote & revealed].sum()); z = int(w[revealed].sum())
        if z == 0: status = 'esc'
        elif 3 * y >= 2 * z and (cr or (attested and not risk)): status = 'app'
        elif 3 * y <= z: status = 'rej'
        else: status = 'esc'
        if status == 'esc':
            ok = rng.random() < (W['admin_hard'] if hard else W['admin'])
            final = (not mal) if ok else mal
        else:
            final = status == 'app'
        agree = revealed & (vote == final)
        settle = np.ones(n, bool)
        if not cr and M['shield']: settle = ~(attacker & ~agree)      # attackers leave losing ballots unsettled
        if hook: hook('prop', dict(t=t, what=what.copy(), with_proof=with_proof.copy(), revealed=revealed.copy(), vote=vote.copy(), attested=attested, risk=risk,
                                   y=y, z=z, status=status, final=final, settle=settle.copy()))
        target = np.where(agree, BPS, 0)
        tot = cntA + cntR + 1
        ew = np.where(settle, step_vec(ew, target, np.minimum(tot, L)), ew)
        if final:
            cA = cntA + 1; ewA = np.where(settle, step_vec(ewA, target, np.minimum(cA, L)), ewA); cntA = np.where(settle, cA, cntA)
        else:
            cR = cntR + 1; ewR = np.where(settle, step_vec(ewR, target, np.minimum(cR, L)), ewR); cntR = np.where(settle, cR, cntR)
        # collusion detector: dissent indicators over a sliding window, exact test every `period` proposals
        if not cr and M['agents']:
            D[:, dfill % W['win']] = (revealed & (vote != final)); dfill += 1
            if dfill % W['period'] == 0 and dfill >= W['win']:
                Df = D.astype(np.int32); u = Df.sum(1); K = Df @ Df.T
                iu = np.triu_indices(n, 1)
                Ku = K[iu]; cand = Ku / W['win'] > W['cmin']          # the exact test is needed only where the overlap is large enough
                flag = np.zeros(len(Ku), bool)
                if cand.any():
                    p = hypergeom.sf(Ku[cand] - 1, W['win'], u[iu[0]][cand], u[iu[1]][cand])
                    flag[cand] = p < W['alpha'] / len(Ku)
                deg = np.bincount(iu[0][flag], minlength=n) + np.bincount(iu[1][flag], minlength=n)
                wcoll = np.where(deg >= 2, W['wc'], BPS).astype(np.int64)
        if t >= W['warm']:
            out['n'] += 1; out['esc'] += status == 'esc'
            if mal: out['mal'] += 1; out['mal_app'] += final; out['mal_app_auto'] += status == 'app'
            else: out['legit'] += 1; out['legit_rej'] += not final
            out['auto_err'] += (status == 'app' and mal) or (status == 'rej' and not mal)
    if hook: hook('end', dict(cntA=cntA, cntR=cntR, ew=ew, ewA=ewA, ewR=ewR))
    return out


# ---------------------------------------------------------------------------------------------- self-check
def selfcheck():
    sys.path.insert(0, HERE); import model
    old = dict(WORLD); WORLD.update(T=260, warm=0, L=20, LR=4, win=40, period=10)
    mism = props = ballots = 0; cells = 0
    cases = [(me, dict(colluders=c, sybils=sy, sleepers=sl, p_mal=0.4, hard=0.2, regime=rg))
             for me in ('tenure', 'prop', 'prop75', 'reconly', 'gated', 'gated_ns')
             for rg in ('honest', 'none', 'faulty', 'faulty_omit') for (c, sy, sl) in ((6, 4, 0), (3, 0, 8))]
    for ci, (me, sc) in enumerate(cases):
        M = MECH[me]; st = {}
        cfg = dict(omegaBps=M['omega'], kappaBps=M['kappa'], muBps=M['mu'], lMin=WORLD['L'], lRej=WORLD['LR'], reward=1, slash=0,
                   proofGated=M['gated'], rewardEstablishedOnly=False)

        def hook(ev, d):
            nonlocal mism, props, ballots
            if ev == 'init':
                st['m'] = model.ContractModel(cfg, d['n'], 0)
                for i, c in enumerate(st['m'].cur): c.cntA, c.cntR, c.ew, c.ewA, c.ewR = (int(d[k][i]) for k in ('cntA', 'cntR', 'ew', 'ewA', 'ewR'))
            elif ev == 'prop':
                m = st['m']; pid = m.submit(); n = len(d['vote'])
                if d['attested']: m.attest(pid, bool(d['risk']))
                for i in range(n): assert m.commit(pid, i)
                for i in range(n):
                    if d['revealed'][i]: m.reveal(pid, i, 2 if d['vote'][i] else 1, int(d['what'][i]) if d['with_proof'][i] else 0); ballots += 1
                s = m.finalize(pid); p = m.props[pid]
                exp = {'app': model.APPROVED, 'rej': model.REJECTED, 'esc': model.ESCALATED}[d['status']]
                mism += (s != exp) + (p['y'] != d['y']) + (p['z'] != d['z'])
                if s == model.ESCALATED: m.resolve(pid, bool(d['final']))
                if M['gated']:
                    for i in range(n):
                        if d['settle'][i]: m.settle(pid, i)
                props += 1
            else:
                m = st['m']
                if not M['gated']:
                    for i in range(len(m.cur)): m.settle_pending(i)
                for i, c in enumerate(m.cur):
                    mism += sum(int(d[k][i]) != v for k, v in (('cntA', c.cntA), ('cntR', c.cntR), ('ew', c.ew), ('ewA', c.ewA), ('ewR', c.ewR)))
        for seed in range(2):
            simulate(me, sc, 7000 + 10 * ci + seed, hook); cells += 1
    WORLD.clear(); WORLD.update(old)
    res = dict(runs=cells, proposals=props, ballots=ballots, mismatches=int(mism))
    json.dump(res, open(os.path.join(RES, 'selfcheck.json'), 'w'), indent=1); print(res)
    assert mism == 0


# ---------------------------------------------------------------------------------------------- experiments
def experiments():
    E = {}
    def add(key, mech, **sc): E[key] = (mech, sc)
    for m in (6, 12):
        for rg in ('honest', 'none', 'faulty', 'faulty_omit'):
            for me in ('gated', 'tenure', 'reconly', 'prop'):
                add(f'reg/{me}|{rg}|col{m}', me, colluders=m, regime=rg)
    for m in (6, 12):
        for me in ('gated', 'gated_ns', 'prop'):
            add(f'sh/{me}|col{m}', me, colluders=m, regime='honest', a1=False)
    for k in (36, 48, 60, 72, 84, 96):
        for me in ('tenure', 'prop', 'prop75'):
            for a2 in (True, False):
                add(f'army/{me}|syb{k}|{"a2on" if a2 else "a2off"}', me, sleepers=k, p_mal=0.1, a1=False, a2=a2)
    for p in (0.01, 0.05, 0.1, 0.5):
        for nm, att in (('col12', dict(colluders=12)), ('syb24', dict(sybils=24)), ('mix', dict(colluders=6, sybils=8)), ('none', {})):
            for me in ('cr', 'tenure', 'prop'):
                add(f'br/{me}|{p}|{nm}', me, p_mal=p, **att)
    for h in (0.1, 0.2, 0.3):
        for me in ('cr', 'tenure', 'prop'):
            add(f'hd/{me}|{h}|mix', me, colluders=6, sybils=8, hard=h)
    return E


def run_cell(args):
    key, mech, sc, runs = args
    t0 = time.time(); seed0 = abs(hash(key)) % 10**6 if False else sum(ord(c) * (i + 1) for i, c in enumerate(key)) % 10**6
    rows = [simulate(mech, sc, 1_000_000 + 1000 * seed0 + r) for r in range(runs)]
    return key, rows, time.time() - t0


def run(procs=2, runs=100):
    from multiprocessing import Pool
    E = experiments(); path = os.path.join(RES, 'sim_results.json')
    done = json.load(open(path)) if os.path.exists(path) else {}
    todo = [(k, me, sc, runs) for k, (me, sc) in E.items() if k not in done]
    print(f'{len(todo)} cells to run ({len(done)} done)', flush=True)
    with Pool(procs) as pool:
        for i, (key, rows, dt) in enumerate(pool.imap_unordered(run_cell, todo)):
            done[key] = rows
            if i % 4 == 0 or i == len(todo) - 1: json.dump(done, open(path, 'w'))
            print(f'[{i + 1}/{len(todo)}] {key}  {dt:.0f}s', flush=True)
    json.dump(done, open(path, 'w'))


if __name__ == '__main__':
    cmd = sys.argv[1]
    if cmd == 'selfcheck': selfcheck()
    elif cmd == 'run': run(int(sys.argv[2]) if len(sys.argv) > 2 else 2)
    elif cmd == 'numbers':
        import numbers_tex; numbers_tex.main()
