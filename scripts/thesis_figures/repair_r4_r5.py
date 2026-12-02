"""Thesis figure and table: R5 (benefit/cost order) against R4 (benefit order) on TravelPlanner, Qwen, 308 queries.

In the thesis R5 is called RBC (selettiva per beneficio/costo) and R4 RB (selettiva per beneficio).

Reads the saved offline analyses of the three Qwen blocks (no network, no model call, no evaluator).
Writes:
    tesi/figure/grafici/riparazione_r4_r5.pdf   vector figure, fonts from pdflatex (same as the thesis)
    tesi/tabelle/riparazione_r4_r5.tex  booktabs tabular, numbers taken from the same data
    docs/tesi/dati/riparazione_r4_r5.json    the aggregates used by both

    python3 -I -B scripts/thesis_figures/repair_r4_r5.py
"""
import json
import statistics
from pathlib import Path

import matplotlib
matplotlib.use('pgf')
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BLOCKS = (
    '6cad1012b50b0b97ef5bbe19eee5a6c880f4440973711180fc20f248293627db',
    '7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b',
    'd1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e',
)
CHECK = ROOT / 'docs/reports/thesis_tables_20261127.metrics.json'
OUT_FIG = ROOT / 'tesi/figure/grafici/riparazione_r4_r5.pdf'
OUT_TAB = ROOT / 'tesi/tabelle/riparazione_r4_r5.tex'
OUT_DAT = ROOT / 'docs/tesi/dati/riparazione_r4_r5.json'
CONDS = ('D-chain', 'D-auto')
GRAFO = {'D-chain': 'GC', 'D-auto': 'GM'}   # thesis names, as in stile.GRAFO
ARMS = ('R4', 'R5')
BUDGET = 12
# thesis-wide colours: R5 blue, R4 aqua (global repair stays orange in the other figures)
# thesis names (code names R4/R5 stay in the data and in the appendix mapping table)
NAME = {'R4': 'RB', 'R5': 'RBC'}
STYLE = {'R5': dict(color='#2a78d6', linestyle='-', marker='o', label='RBC: beneficio/costo'),
         'R4': dict(color='#1baf7a', linestyle='--', marker='s', label='RB: solo beneficio')}
INK, MUTED, GRID = '#1a1a1a', '#55534f', '#dcdad5'
TEXT_WIDTH_IN = 15 / 2.54   # \textwidth of TesiDiaUniroma3: A4 with margins 3.5 cm and 2.5 cm


def load():
    qs = []
    for sha in BLOCKS:
        p = ROOT / f'results/rq0/final_test/{sha}-supervision/offline-analysis/operational-analysis.json'
        qs += json.loads(p.read_text())['queries']
    return qs


def aggregate(qs):
    out = {}
    for cond in CONDS:
        first, total = {a: [] for a in ARMS}, {a: 0 for a in ARMS}
        for q in qs:
            x = q['conditions'][cond]
            if x['outcome'] != 'FAIL':
                continue
            for a in ARMS:
                r = x['arms'].get(a) or {}
                fr = r.get('first_recovery')
                first[a].append(fr['calls'] if (r.get('recovered') and fr) else None)
                total[a] += (r.get('cost') or {}).get('calls') or 0
        n = len(first['R4'])
        both = [(c4, c5) for c4, c5 in zip(first['R4'], first['R5']) if c4 is not None and c5 is not None]
        out[cond] = dict(
            eligible=n,
            paired=dict(both=len(both),
                        only_R4=sum(1 for c4, c5 in zip(first['R4'], first['R5']) if c4 is not None and c5 is None),
                        only_R5=sum(1 for c4, c5 in zip(first['R4'], first['R5']) if c5 is not None and c4 is None),
                        both_R5_sooner=sum(1 for c4, c5 in both if c5 < c4),
                        both_R4_sooner=sum(1 for c4, c5 in both if c4 < c5)),
            arms={a: dict(saved=sum(c is not None for c in first[a]),
                          calls_total=total[a],
                          median_calls_to_save=statistics.median([c for c in first[a] if c is not None]),
                          saved_within={k: sum(1 for c in first[a] if c is not None and c <= k)
                                        for k in range(BUDGET + 1)})
                  for a in ARMS})
    return out


def check(agg):
    """The numbers must match the published A1 tables of 27/11."""
    ref = json.loads(CHECK.read_text())['travelplanner']['a1_repair_curves']
    for cond in CONDS:
        for a in ARMS:
            r, m = ref[cond][a], agg[cond]['arms'][a]
            assert r['eligible'] == agg[cond]['eligible'], (cond, a)
            assert r['saved'] == m['saved'] and r['calls_total'] == m['calls_total'], (cond, a)
            for g, v in r['saved_within_calls'].items():
                if int(g) <= BUDGET:
                    assert m['saved_within'][int(g)] == v, (cond, a, g)


def figure(agg):
    plt.rcParams.update({
        'pgf.texsystem': 'pdflatex', 'pgf.rcfonts': False, 'font.family': 'serif',
        'pgf.preamble': r'\usepackage[utf8]{inputenc}\usepackage[T1]{fontenc}',
        'font.size': 9, 'axes.labelsize': 9, 'xtick.labelsize': 8.5, 'ytick.labelsize': 8.5,
        'legend.fontsize': 8.5, 'axes.edgecolor': MUTED, 'axes.labelcolor': INK,
        'xtick.color': MUTED, 'ytick.color': MUTED, 'axes.linewidth': 0.6,
        'xtick.major.width': 0.6, 'ytick.major.width': 0.6})
    fig, axes = plt.subplots(1, 2, figsize=(TEXT_WIDTH_IN, 2.55), sharey=True)
    xs = list(range(BUDGET + 1))
    for ax, cond, tag in zip(axes, CONDS, ('(a)', '(b)')):
        n = agg[cond]['eligible']
        for a in ('R5', 'R4'):
            st = STYLE[a]
            ys = [100 * agg[cond]['arms'][a]['saved_within'][k] / n for k in xs]
            ax.step(xs, ys, where='post', color=st['color'], linestyle=st['linestyle'], linewidth=1.6,
                    label=st['label'])
            ax.plot(xs, ys, linestyle='none', marker=st['marker'], markersize=3.6, color=st['color'],
                    markeredgecolor='white', markeredgewidth=0.6)
        r4 = agg[cond]['arms']['R4']['saved_within'][4]
        r5 = agg[cond]['arms']['R5']['saved_within'][4]
        ax.plot([4, 4], [0, 86], color=MUTED, linewidth=0.6, linestyle=':')
        ax.text(7.0, 24, f'entro 4 chiamate:\n{NAME["R5"]} {100 * r5 / n:.0f}\\%, {NAME["R4"]} {100 * r4 / n:.0f}\\%',
                ha='left', va='center', fontsize=8, color=INK)
        ax.text(0.02, 0.98, f'{tag} {GRAFO[cond]}, {n} piani da riparare', transform=ax.transAxes,
                ha='left', va='top', fontsize=8.5, color=INK)
        ax.set_xlim(-0.35, BUDGET + 0.35)
        ax.set_xticks(range(0, BUDGET + 1, 2))
        ax.set_ylim(-2, 100)
        ax.set_yticks(range(0, 101, 20))
        ax.set_xlabel('Chiamate al modello spese nella riparazione')
        ax.grid(axis='y', color=GRID, linewidth=0.5)
        ax.set_axisbelow(True)
        ax.spines[['top', 'right']].set_visible(False)
    axes[0].set_ylabel(r'Piani salvati (\%)')
    h, lab = axes[0].get_legend_handles_labels()
    fig.legend(h, lab, loc='upper center', ncol=2, frameon=False, bbox_to_anchor=(0.5, 1.0),
               handlelength=2.6)
    fig.subplots_adjust(left=0.085, right=0.99, top=0.86, bottom=0.19, wspace=0.08)
    OUT_FIG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_FIG, metadata={'Creator': None, 'Producer': None, 'CreationDate': None})
    plt.close(fig)


def num(x):
    return f'{x:.1f}'.replace('.', ',') if isinstance(x, float) and not x.is_integer() else f'{int(x)}'


def table(agg):
    metrics = [
        ('Salvati a budget pieno (12 chiamate)', lambda m: m['saved']),
        ('Salvati entro 2 chiamate', lambda m: m['saved_within'][2]),
        ('Salvati entro 4 chiamate', lambda m: m['saved_within'][4]),
        ('Mediana delle chiamate al salvataggio', lambda m: num(float(m['median_calls_to_save']))),
        ('Chiamate spese in totale', lambda m: m['calls_total']),
        ('Chiamate per piano salvato', lambda m: num(round(m['calls_total'] / m['saved'], 1))),
    ]
    rows = [' & '.join(['Piani da riparare'] + [rf'\multicolumn{{2}}{{c}}{{{agg[c]["eligible"]}}}' for c in CONDS])
            + r' \\', r'\midrule']
    for label, f in metrics:
        rows.append(' & '.join([label] + [str(f(agg[c]['arms'][a])) for c in CONDS for a in ARMS]) + r' \\')
    p = {c: agg[c]['paired'] for c in CONDS}
    rows += [r'\midrule',
             ' & '.join([f'Salvati da entrambi: {NAME["R5"]} arriva prima']
                        + [rf'\multicolumn{{2}}{{c}}{{{p[c]["both_R5_sooner"]} su {p[c]["both"]}}}' for c in CONDS])
             + r' \\']
    body = '\n'.join(rows)
    tex = rf"""% Generato da scripts/thesis_figures/repair_r4_r5.py: non modificare a mano.
\begin{{tabular}}{{@{{}}lrrrr@{{}}}}
\toprule
 & \multicolumn{{2}}{{c}}{{{GRAFO[CONDS[0]]}}} & \multicolumn{{2}}{{c}}{{{GRAFO[CONDS[1]]}}} \\
\cmidrule(lr){{2-3}}\cmidrule(l){{4-5}}
 & {NAME['R4']} & {NAME['R5']} & {NAME['R4']} & {NAME['R5']} \\
\midrule
{body}
\bottomrule
\end{{tabular}}
"""
    OUT_TAB.parent.mkdir(parents=True, exist_ok=True)
    OUT_TAB.write_text(tex)


def main():
    agg = aggregate(load())
    check(agg)
    OUT_DAT.parent.mkdir(parents=True, exist_ok=True)
    OUT_DAT.write_text(json.dumps(agg, indent=1, sort_keys=True) + '\n')
    figure(agg)
    table(agg)
    for p in (OUT_FIG, OUT_TAB, OUT_DAT):
        print(p.relative_to(ROOT))


if __name__ == '__main__':
    main()
