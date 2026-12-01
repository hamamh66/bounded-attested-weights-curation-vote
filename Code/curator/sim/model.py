#!/usr/bin/env python3
"""Transaction-level reference model of HardenedCurator.sol and generator of the conformance traces.

The model mirrors the contract operation by operation (lazy settlement, order of the pending list, integer
arithmetic in basis points). `python3 model.py traces` writes results/traces.json, which test/run_all.js replays
on the contract, comparing statuses, tallies and every curator's record.
"""
import json, os, random, sys

BPS = 10_000
HERE = os.path.dirname(os.path.abspath(__file__))
OPEN, APPROVED, REJECTED, ESCALATED = 1, 2, 3, 4


def step(cur, target, n):
    return cur + (target - cur) // n if target >= cur else cur - (cur - target) // n


class Cur:
    def __init__(self, stake):
        self.stake, self.cntA, self.cntR, self.ew, self.ewA, self.ewR, self.credit = stake, 0, 0, 0, 0, 0, 0
        self.pending = []

    def rec(self):
        return [self.stake, self.cntA, self.cntR, self.ew, self.ewA, self.ewR, self.credit]


class ContractModel:
    def __init__(self, cfg, n, stake):
        self.c = cfg; self.cur = [Cur(stake) for _ in range(n)]; self.props = {}; self.next = 1

    def established(self, i):
        c, g = self.cur[i], self.c
        if c.cntA + c.cntR < g['lMin']:
            return False
        if g['proofGated']:
            return c.ew >= g['muBps']
        return c.cntR >= g['lRej'] and c.ewA >= g['muBps'] and c.ewR >= g['muBps']

    def clip(self, i, w):
        w = min(w, BPS)
        return max(w, self.c['omegaBps']) if self.established(i) else min(w, self.c['kappaBps'])

    def submit(self):
        i = self.next; self.next += 1
        self.props[i] = dict(status=OPEN, att=False, risk=False, final=False, decided=False, y=0, z=0, commit={}, revealed={}, settled=set())
        return i

    def attest(self, pid, risk):
        p = self.props[pid]; p['att'] = True; p['risk'] = risk

    def _settle(self, pid, i):
        p, c, g = self.props[pid], self.cur[i], self.c
        p['settled'].add(i)
        was = self.established(i)
        v = p['revealed'].get(i, 0)
        ok = v != 0 and ((v == 2) == p['final'])
        target = BPS if ok else 0
        total = c.cntA + c.cntR + 1
        c.ew = step(c.ew, target, min(total, g['lMin']))
        if p['final']:
            c.cntA += 1; c.ewA = step(c.ewA, target, min(c.cntA, g['lMin']))
        else:
            c.cntR += 1; c.ewR = step(c.ewR, target, min(c.cntR, g['lMin']))
        if ok:
            if not g['rewardEstablishedOnly'] or was:
                c.credit += g['reward']
        else:
            c.stake -= min(c.stake, g['slash'])

    def settle_pending(self, i):
        q = self.cur[i].pending; k = 0
        while k < len(q):
            pid = q[k]
            if self.props[pid]['decided']:
                if i not in self.props[pid]['settled']:
                    self._settle(pid, i)
                q[k] = q[-1]; q.pop()
            else:
                k += 1

    def commit(self, pid, i):
        """Returns False when the contract reverts with TooManyPending."""
        if not self.c['proofGated']:
            self.settle_pending(i)
            if len(self.cur[i].pending) >= 32:
                return False
        self.props[pid]['commit'][i] = True; self.cur[i].pending.append(pid)
        return True

    def reveal(self, pid, i, vote, w):
        p = self.props[pid]
        if not self.c['proofGated']:
            self.settle_pending(i)
        cw = self.clip(i, w)
        p['revealed'][i] = vote; p['z'] += cw
        if vote == 2:
            p['y'] += cw
        return cw

    def finalize(self, pid):
        p = self.props[pid]; y, z = p['y'], p['z']
        if z == 0: s = ESCALATED
        elif 3 * y >= 2 * z and p['att'] and not p['risk']: s = APPROVED
        elif 3 * y <= z: s = REJECTED
        else: s = ESCALATED
        p['status'] = s
        if s == APPROVED: p['final'] = True; p['decided'] = True
        elif s == REJECTED: p['decided'] = True
        return s

    def resolve(self, pid, approve):
        p = self.props[pid]; p['status'] = APPROVED if approve else REJECTED; p['final'] = approve; p['decided'] = True

    def settle(self, pid, i):
        if i not in self.props[pid]['settled']:
            self._settle(pid, i)


def make_trace(rng, cfg, n_cur, n_prop, adversarial=False):
    m = ContractModel(cfg, n_cur, stake=400)
    ops = []; unresolved = []
    for _ in range(n_prop):
        pid = m.submit(); ops.append(dict(op='submit', id=pid))
        attested = rng.random() >= 0.15
        weights = {}
        if attested:
            risk = rng.random() < 0.2
            for i in range(n_cur):
                if rng.random() >= (0.5 if adversarial else 0.2):                 # the other leaves are omitted from the tree
                    weights[i] = rng.choice([0, 0, 2500, 5000, 7500, 10000, 10000, 12000])
            if not weights:
                weights[0] = 10000
            m.attest(pid, risk); ops.append(dict(op='attest', id=pid, risk=risk, weights={str(k): v for k, v in weights.items()}))
        voters = [i for i in range(n_cur) if rng.random() < 0.85]
        for i in voters:
            vote = rng.choice([1, 2])
            ok = m.commit(pid, i)
            ops.append(dict(op='commit', id=pid, cur=i, vote=vote, expectRevert=not ok))
        voters = [i for i in voters if i in m.props[pid]['commit']]
        ops.append(dict(op='mine', id=pid, to='reveal'))
        for i in voters:
            if rng.random() < 0.08:
                continue                                                           # never revealed
            has_leaf = attested and i in weights
            if cfg['proofGated'] and not has_leaf:
                ops.append(dict(op='revealBlocked', id=pid, cur=i)); continue      # the contract must refuse it
            with_proof = has_leaf and (cfg['proofGated'] or rng.random() < 0.8)
            w = weights[i] if with_proof else 0
            vote = next(o['vote'] for o in reversed(ops) if o['op'] == 'commit' and o['id'] == pid and o['cur'] == i)
            cw = m.reveal(pid, i, vote, w)
            ops.append(dict(op='reveal', id=pid, cur=i, proof=with_proof, w=w, expectWeight=cw))
        ops.append(dict(op='mine', id=pid, to='end'))
        s = m.finalize(pid)
        ops.append(dict(op='finalize', id=pid, expect=dict(status=s, y=m.props[pid]['y'], z=m.props[pid]['z'])))
        if s == ESCALATED:
            unresolved.append(pid)
        for q in list(unresolved):
            if rng.random() < 0.7:
                ap = rng.random() < 0.5; m.resolve(q, ap); unresolved.remove(q); ops.append(dict(op='resolve', id=q, approve=ap))
        for _ in range(2):                                                         # settlements by a keeper (or by the curator itself)
            q = rng.randrange(1, m.next); i = rng.randrange(n_cur)
            if m.props[q]['decided'] and i in m.props[q]['commit']:
                m.settle(q, i); ops.append(dict(op='settle', id=q, cur=i))
        ops.append(dict(op='check', records=[c.rec() for c in m.cur], est=[m.established(i) for i in range(n_cur)],
                        pending=[len(c.pending) for c in m.cur]))
    return dict(cfg=cfg, nCur=n_cur, stake=400, ops=ops)


def base_cfg(**kw):
    c = dict(omegaBps=5000, kappaBps=0, muBps=6000, lMin=6, lRej=2, reward=7, slash=3, commitBlocks=400, revealBlocks=400,
             proofGated=False, rewardEstablishedOnly=False)
    c.update(kw); return c


def main():
    rng = random.Random(20261201)
    traces = []
    for k in range(6):
        traces.append(make_trace(rng, base_cfg(), 10, 30))
    for k in range(3):
        traces.append(make_trace(rng, base_cfg(kappaBps=2500, omegaBps=2500, rewardEstablishedOnly=True), 10, 30))
    for k in range(3):
        traces.append(make_trace(rng, base_cfg(), 10, 30, adversarial=True))
    for k in range(3):
        traces.append(make_trace(rng, base_cfg(proofGated=True, kappaBps=2500, muBps=7000), 10, 30))
    os.makedirs(os.path.join(HERE, '..', 'results'), exist_ok=True)
    json.dump(traces, open(os.path.join(HERE, '..', 'results', 'traces.json'), 'w'))
    n_ops = sum(len(t['ops']) for t in traces)
    print('traces', len(traces), 'ops', n_ops, 'proposals', sum(1 for t in traces for o in t['ops'] if o['op'] == 'submit'),
          'reveals', sum(1 for t in traces for o in t['ops'] if o['op'] == 'reveal'))


if __name__ == '__main__':
    main()
