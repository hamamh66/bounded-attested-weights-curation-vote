#!/usr/bin/env python3
"""Exchange law for attested weights: exhaustive checks, exact probabilities, figure.

Reproduces every number of the subsection "The price of attested weights" and the
figure Figures/fig_exchange.pdf. Standard library plus matplotlib; exact rational
arithmetic throughout (no floating point in any check).

Usage:  python3 Code/exchange_law.py            (run from the project root)
Writes: Sections/NumbersTheory.tex, Figures/fig_exchange.pdf, Code/exchange_law_results.json
"""
import itertools, json, os, sys
from fractions import Fraction as Fr
from math import comb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INF = 10**9


def rem(k, omega, B):
    """Weight an attestation can remove from k established accounts that vote alike:
    at most B of them are named, each named account is lowered to the floor omega."""
    return (1 - omega) * min(B, k)


# ----------------------------------------------------------------------------------------
# 1. Exhaustive check of the exact approval / rejection conditions (integer arithmetic)
# ----------------------------------------------------------------------------------------
def compositions(n, parts):
    if parts == 1:
        yield (n,)
        return
    for i in range(n + 1):
        for rest in compositions(n - i, parts - 1):
            yield (i,) + rest


def exhaustive():
    SC = 40                                   # common denominator of every weight used
    thetas = [(2, 3), (3, 5), (3, 4)]
    omegas = [Fr(0), Fr(1, 4), Fr(1, 2), Fr(3, 4), Fr(1)]
    kappas = [Fr(0), Fr(1, 10), Fr(1, 4)]
    stats = dict(configs=0, allocations=0, mismatch_app=0, mismatch_rej=0,
                 app_possible=0, rej_possible=0)
    for (p, q), om, ka in itertools.product(thetas, omegas, kappas):
        w_fl, w_mid = int(om * SC), int((1 + om) / 2 * SC)      # named: floor, or an interior weight
        k_hi = int(ka * SC)
        for a, n, aN, rN in itertools.product(range(5), range(5), range(3), range(3)):
            for B in list(range(a + n + 1)) + [INF]:
                app = rej = False
                for (a0, a1, a2) in compositions(a, 3):          # approvers: unnamed, floor, interior
                    for (n0, n1, n2) in compositions(n, 3):      # rejecters: the same
                        if a1 + a2 + n1 + n2 > B:
                            continue
                        ya = a0 * SC + a1 * w_fl + a2 * w_mid
                        zr = n0 * SC + n1 * w_fl + n2 * w_mid
                        for xa in range(aN + 1):                  # newcomers at kappa (the others at 0)
                            for xr in range(rN + 1):
                                Y = ya + xa * k_hi
                                Z = Y + zr + xr * k_hi
                                stats['allocations'] += 1
                                if Z > 0 and q * Y >= p * Z:
                                    app = True
                                if Z > 0 and q * Y <= (q - p) * Z:
                                    rej = True
                # closed forms (Proposition "budgeted exceptions")
                app_cf = ((q - p) * (a + ka * aN) >= p * (n - rem(n, om, B))) and (a + ka * aN > 0)
                rej_cf = (p * (a - rem(a, om, B)) <= (q - p) * (n + ka * rN)) and (n + ka * rN > 0)
                stats['configs'] += 1
                stats['mismatch_app'] += (app != app_cf)
                stats['mismatch_rej'] += (rej != rej_cf)
                stats['app_possible'] += app
                stats['rej_possible'] += rej
    return stats


# ----------------------------------------------------------------------------------------
# 2. Tolerances and the exchange law
# ----------------------------------------------------------------------------------------
def thresholds(h, om, B, r):
    """Real-valued thresholds for h established rejecters and no newcomers.
    m_h: automatic approval is impossible under every attestation  iff  approvers < m_h.
    m_f: some attestation prevents automatic approval               iff  approvers < m_f."""
    m_h = r * (h - rem(h, om, B))
    if om > 0 and r * h / om <= B:            # the whole coalition can be named
        m_f = r * h / om
    elif om == 0 and B >= INF:
        m_f = None                            # unbounded: every approver can be removed
    else:
        m_f = r * h + (1 - om) * B            # B approvers named, the others at full weight
    return m_h, m_f


def exchange_law():
    out = dict(cases=0, violations=0, equalities=0, strict=0, floor_cases=0, floor_bad=0)
    for (p, q) in [(2, 3), (3, 5), (3, 4)]:
        r = Fr(p, q - p)
        for h in range(1, 121):
            for om in [Fr(i, 20) for i in range(0, 21)]:
                # unbudgeted floor: product must equal r^2 h^2 exactly (omega > 0)
                m_h, m_f = thresholds(h, om, INF, r)
                if om > 0:
                    out['floor_cases'] += 1
                    out['floor_bad'] += (m_h * m_f != r * r * h * h)
                for B in range(0, 4 * h + 1):
                    m_h, m_f = thresholds(h, om, B, r)
                    if m_f is None:
                        continue
                    out['cases'] += 1
                    prod = m_h * m_f
                    if prod > r * r * h * h:
                        out['violations'] += 1
                    elif prod == r * r * h * h:
                        out['equalities'] += 1
                    else:
                        out['strict'] += 1
    return out


def brute_thresholds():
    """Independent integer check of both thresholds against the decision rule itself."""
    bad = n = 0
    for (p, q) in [(2, 3), (3, 5), (3, 4)]:
        r = Fr(p, q - p)
        for h in range(1, 31):
            for om in [Fr(0), Fr(1, 4), Fr(1, 2), Fr(3, 4), Fr(1)]:
                for B in list(range(0, 2 * h + 1, max(1, h // 4))) + [INF]:
                    m_h, m_f = thresholds(h, om, B, r)
                    for m in range(0, 8 * h + 2):
                        # hostile: name rejecters; faithful: name approvers
                        y_host, z_host = Fr(m), m + h - rem(h, om, B)
                        hostile_app = m > 0 and q * y_host >= p * z_host
                        y_f = m - rem(m, om, B)
                        faithful_app = y_f > 0 and q * y_f >= p * (y_f + h)
                        n += 1
                        bad += (hostile_app != (m >= m_h and m > 0))
                        if m_f is not None:
                            bad += (faithful_app != (m >= m_f))
                        else:
                            bad += faithful_app
    return dict(points=n, mismatches=bad)


# ----------------------------------------------------------------------------------------
# 3. Exact probabilities in the stylised model of Proposition 3
# ----------------------------------------------------------------------------------------
def binom_pmf(h, a):
    return [comb(h, k) * a**k * (1 - a)**(h - k) for k in range(h + 1)]


def probs(h, m, a, om, B, r=Fr(2)):
    """h honest established curators reject independently w.p. a (else approve), m established
    colluders approve. Returns (P[a hostile attestation can force automatic approval],
    P[automatic approval although a faithful attestation names the colluders])."""
    ph = pf = Fr(0)
    for k, pk in enumerate(binom_pmf(h, a)):           # k honest rejecters
        app = m + (h - k)
        if app > 0 and app >= r * (k - rem(k, om, B)):
            ph += pk
        y = (m - rem(m, om, B)) + (h - k)
        if y > 0 and y >= r * k:
            pf += pk
    return ph, pf


def fmt_p(x):
    x = float(x)
    if x == 0:
        return '0'
    if x >= 0.9995:
        return '$>0.999$' if x < 1 else '1'
    if x >= 0.001:
        return f'{x:.3f}'
    e = 0
    while x < 1:
        x *= 10; e -= 1
    return f'${x:.1f}\\times10^{{{e}}}$'


def main():
    num = {}
    ex = exhaustive()
    assert ex['mismatch_app'] == 0 and ex['mismatch_rej'] == 0, ex
    law = exchange_law()
    assert law['violations'] == 0 and law['floor_bad'] == 0, law
    bt = brute_thresholds()
    assert bt['mismatches'] == 0, bt

    def sep(n):
        return f'{n:,}'.replace(',', '\\,')
    num['xl/configs'] = sep(ex['configs']); num['xl/allocations'] = sep(ex['allocations'])
    num['xl/mismatch'] = str(ex['mismatch_app'] + ex['mismatch_rej'])
    num['xl/lawCases'] = sep(law['cases']); num['xl/lawViol'] = str(law['violations'])
    num['xl/lawEq'] = sep(law['equalities']); num['xl/lawStrict'] = sep(law['strict'])
    num['xl/floorCases'] = sep(law['floor_cases']); num['xl/floorBad'] = str(law['floor_bad'])
    num['xl/thrPoints'] = sep(bt['points']); num['xl/thrMismatch'] = str(bt['mismatches'])

    a = Fr(85, 100)
    designs = [('w0', Fr(0), INF), ('w25', Fr(1, 4), INF), ('w50', Fr(1, 2), INF),
               ('w75', Fr(3, 4), INF), ('w100', Fr(1), INF)]
    scen = [('h24m6', 24, 6, a), ('h18m12', 18, 12, a), ('h24m30', 24, 30, a),
            ('h24m60', 24, 60, a), ('h24m6hard', 24, 6, Fr(55, 100))]
    table = {}
    for sk, h, m, acc in scen:
        for dk, om, B in designs:
            ph, pf = probs(h, m, acc, om, B)
            num[f'xl/{sk}/{dk}/host'] = fmt_p(ph); num[f'xl/{sk}/{dk}/faith'] = fmt_p(pf)
            table[f'{sk}/{dk}'] = (float(ph), float(pf))
    # cross-check with the value printed after Proposition 3 of the paper (h=24, m=6, omega=1/2)
    num['xl/crosscheck_p24_6'] = fmt_p(probs(24, 6, a, Fr(1, 2), INF)[0])
    num['xl/crosscheck_p18_12'] = fmt_p(probs(18, 12, a, Fr(1, 2), INF)[0])

    # probability that the premise of the weight-floor theorem fails (proposition on the binomial model) and Hoeffding bounds
    from math import exp
    def premise_fail(h, m, acc):
        B = (h + m) // 2                                         # omega = 1/2, kappa = 0, theta = 2/3
        pmf = binom_pmf(h, acc); p = sum(pmf[:B + 1])
        hoef = exp(-2 * h * (float(acc) - B / h) ** 2) if acc * h > B else None
        return p, hoef
    for key, (h, m, acc) in {'p24_6': (24, 6, a), 'p18_12': (18, 12, a), 'p18_0': (18, 0, a), 'p24_6_hard': (24, 6, Fr(55, 100))}.items():
        p, hoef = premise_fail(h, m, acc)
        num['hp/' + key] = fmt_p(p)
        if hoef is not None: num['hp/hoef_' + key] = f'{hoef:.3f}'

    # lower bound on the fees of building records (Proposition "Cost of an established army")
    import re
    g = float(re.search(r'v@gas/curatorK\\endcsname\{([0-9.]+)\}', open(os.path.join(ROOT, 'Sections', 'Numbers.tex')).read()).group(1))
    L_min, army = 100, 93
    num['xl/farmAccountM'] = '%.1f' % (L_min * g / 1000)
    num['xl/farmArmyG'] = '%.1f' % (army * L_min * g / 1e6)

    with open(os.path.join(ROOT, 'Sections', 'NumbersTheory.tex'), 'w') as f:
        f.write('% generated by Code/exchange_law.py -- do not edit by hand\n')
        for k, v in num.items():
            f.write('\\expandafter\\def\\csname v@%s\\endcsname{%s}\n' % (k, v))
    with open(os.path.join(ROOT, 'Code', 'exchange_law_results.json'), 'w') as f:
        json.dump(dict(exhaustive=ex, law=law, thresholds=bt, table=table), f, indent=1)

    figure()
    print(json.dumps(dict(exhaustive=ex, law=law, thresholds=bt), indent=1))
    for k in sorted(table):
        print(k, '%.3g %.3g' % table[k])


def figure():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.size': 8, 'axes.titlesize': 8.5, 'font.family': 'serif',
                         'pdf.fonttype': 42, 'axes.spines.top': False, 'axes.spines.right': False})
    fig, ax = plt.subplots(1, 2, figsize=(7.0, 3.1))
    r = 2.0
    # (a) the exchange curve
    A = ax[0]
    oms = [i / 200 for i in range(8, 201)]
    A.plot([r * o for o in oms], [r / o for o in oms], color='0.15', lw=1.3, label=r'floor rule: $\tau_h\tau_f=r^2$')
    A.fill_between([r * o for o in oms], [r / o for o in oms], 60, color='0.9', lw=0)
    A.text(1.22, 22, 'not attainable by a\nleaf-local or count-\nbudgeted rule', fontsize=7, color='0.3')
    for o, lab, dx, dy in [(0.25, r'$\omega=0.25$', 0.07, 1.0), (0.5, r'$\omega=0.5$ (selected)', 0.07, 0.5),
                           (0.75, r'$\omega=0.75$', 0.07, 0.3), (1.0, r'$\omega=1$ (no attested weight)', -0.98, -0.33)]:
        A.plot([r * o], [r / o], 'o', ms=5 if o != 0.5 else 7, color='C0' if o != 0.5 else 'C3', zorder=5)
        A.annotate(lab, (r * o, r / o), xytext=(r * o + dx, r / o + dy), fontsize=7)
    # count-budgeted rules (omega = 0, B = beta h): strictly inside
    bx, by = [], []
    for i in range(1, 100):
        b = i / 100
        bx.append(r * (1 - b)); by.append(r + b)
    A.plot(bx, by, color='C2', lw=1.1, ls='--', label=r'count budget $B=\beta\,n_R$, $\omega=0$')
    A.annotate('', xy=(0.04, 40), xytext=(0.30, 40), arrowprops=dict(arrowstyle='->', lw=0.8, color='0.3'))
    A.text(0.33, 37.5, r'$\omega\to0$ (tenure): $\tau_h=0$', fontsize=7, color='0.3')
    A.set_yscale('log'); A.set_xlim(0, 2.08); A.set_ylim(1.5, 60)
    A.set_yticks([2, 4, 8, 16, 32]); A.set_yticklabels(['2', '4', '8', '16', '32'])
    A.set_xlabel(r'hostile tolerance $\tau_h$ (approvers per rejecter)')
    A.set_ylabel(r'faithful tolerance $\tau_f$')
    A.set_title(r'(a) Exchange law, $\theta=2/3$ ($r=2$)')
    A.minorticks_off()
    A.legend(loc='upper center', bbox_to_anchor=(0.5, -0.24), ncol=2, fontsize=6.8, frameon=False)
    # (b) exact probabilities versus coalition size
    Bx = ax[1]
    a = Fr(85, 100); h = 24
    ms = list(range(0, 121))
    for om, col, lab in [(Fr(0), 'C1', r'$\omega=0$'), (Fr(1, 4), 'C0', r'$\omega=0.25$'),
                         (Fr(1, 2), 'C3', r'$\omega=0.5$'), (Fr(1), '0.35', r'$\omega=1$')]:
        ph = [float(probs(h, m, a, om, INF)[0]) for m in ms]
        pf = [float(probs(h, m, a, om, INF)[1]) for m in ms]
        Bx.plot(ms, ph, color=col, lw=1.2, label=lab)
        Bx.plot(ms, pf, color=col, lw=1.2, ls=':')
    Bx.plot([], [], color='0.2', lw=1.2, label='hostile attestation')
    Bx.plot([], [], color='0.2', lw=1.2, ls=':', label='faithful attestation')
    Bx.set_xlabel(r'established colluders $m$ (24 honest, accuracy 0.85)')
    Bx.set_ylabel('P[automatic approval possible]')
    Bx.set_title('(b) Exact probabilities, stylised model')
    Bx.set_xlim(0, 120); Bx.set_ylim(-0.03, 1.03)
    Bx.legend(fontsize=6.8, frameon=False, loc='upper center', bbox_to_anchor=(0.5, -0.24), ncol=3)
    fig.tight_layout(w_pad=2.0)
    fig.savefig(os.path.join(ROOT, 'Figures', 'fig_exchange.pdf'))


if __name__ == '__main__':
    figure() if sys.argv[1:] == ['figure'] else main()
