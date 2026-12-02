"""Figure A1: share of episodes to repair that are saved within a budget of calls, global vs selective.

Reads only the aggregate metrics written by scripts/analyze_thesis_tables.py.

    python3 -I -B scripts/plot_repair_curves.py
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
METRICS = ROOT / 'docs/reports/thesis_tables_20261127.metrics.json'
OUT = ROOT / 'docs/reports/figures/repair_curves_20261127.png'
SELECTIVE, GLOBAL = '#2a78d6', '#eb6834'   # categorical slots 1 and 2 of the reference palette
INK, MUTED, GRID = '#0b0b0b', '#52514e', '#e4e3df'


def main():
    m = json.loads(METRICS.read_text())
    grid = [str(g) for g in m['grid_calls']]
    xs = [int(g) for g in grid]
    tp = m['travelplanner']['a1_repair_curves']['D-chain']
    trip = m['trip_a1_repair_curves']

    def pooled(group, arm):
        rows = [trip[r][group][arm] for r in ('v1.3', 'v1.4')]
        n = sum(r['to_repair'] for r in rows)
        return n, [100 * sum(r['saved_within_calls'][g] for r in rows) / n for g in grid]

    n_tp = tp['R5']['eligible']
    panels = [
        (f'TravelPlanner, Qwen, D-chain ({n_tp} episodi da riparare)',
         [('Selettiva (R5)', SELECTIVE, '-', 'o', [100 * tp['R5']['saved_within_calls'][g] / n_tp for g in grid], ''),
          ('Globale', GLOBAL, '--', 's', [100 * tp['global']['saved_within_calls'][g] / n_tp for g in grid],
           ' (verificatore locale; 7/71 per l\'evaluator ufficiale)')]),
    ]
    n_tr, sel = pooled('A_greedy/guards', 'R5-P1')
    _, glo = pooled('A_greedy/guards', 'global')
    panels.append((f'Trip v1.3 + v1.4, A_greedy guards ({n_tr} episodi da riparare)',
                   [('Selettiva (R5-P1)', SELECTIVE, '-', 'o', sel, ''), ('Globale', GLOBAL, '--', 's', glo, '')]))

    plt.rcParams.update({'font.size': 10, 'axes.edgecolor': MUTED, 'axes.labelcolor': INK,
                         'xtick.color': MUTED, 'ytick.color': MUTED})
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8), sharey=True)
    for ax, (title, series) in zip(axes, panels):
        for label, color, ls, mk, ys, note in series:
            ax.plot(xs, ys, color=color, linestyle=ls, linewidth=2, marker=mk, markersize=6,
                    markeredgecolor='white', markeredgewidth=1.5, label=label)
            ax.annotate(f'{label}: {ys[-1]:.0f}%{note}', (xs[-1], ys[-1]), xytext=(-4, 6), textcoords='offset points',
                        ha='right', fontsize=9, color=INK)
        ax.set_xscale('log', base=2)
        ax.set_xticks(xs)
        ax.set_xticklabels(grid)
        ax.set_ylim(0, 100)
        ax.set_title(title, fontsize=10, color=INK, loc='left')
        ax.set_xlabel('Chiamate di riparazione spese (al più)')
        ax.grid(axis='y', color=GRID, linewidth=0.8)
        ax.spines[['top', 'right']].set_visible(False)
        ax.legend(frameon=False, loc='center right', fontsize=9)
    axes[0].set_ylabel('Episodi salvati (%)')
    fig.tight_layout()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, dpi=200, metadata={'Software': None, 'Creation Time': None})
    print(OUT.relative_to(ROOT))


if __name__ == '__main__':
    main()
