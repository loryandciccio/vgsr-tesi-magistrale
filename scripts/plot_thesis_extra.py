"""Figures from docs/reports/thesis_extra_20261127.metrics.json (aggregates only, no model call).

    python3 -I -B scripts/plot_thesis_extra.py
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, PowerNorm  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
M = json.loads((ROOT / 'docs/reports/thesis_extra_20261127.metrics.json').read_text())
OUT = ROOT / 'docs/reports/figures'
C1, C2, C3, C4 = '#2a78d6', '#eb6834', '#1baf7a', '#eda100'
INK, MUTED, GRID, PALE = '#0b0b0b', '#52514e', '#e4e3df', '#c9c7c1'
plt.rcParams.update({'font.size': 10, 'axes.edgecolor': MUTED, 'axes.labelcolor': INK,
                     'xtick.color': MUTED, 'ytick.color': MUTED, 'axes.titlesize': 10})
EXPORTS = [('LLM da solo (B0)', 'B0-initial'), ('D-fixed (senza archi)', 'D-fixed-initial'),
           ('D-chain senza contesto', 'D-chain-nc-initial'), ('D-chain', 'D-chain-initial'),
           ('D-chain + globale', 'D-chain-global'), ('D-chain + R5', 'D-chain-R5')]


def save(fig, name):
    fig.savefig(OUT / name, dpi=200, metadata={'Software': None, 'Creation Time': None})
    plt.close(fig)
    print(f'docs/reports/figures/{name}')


def fig_outcomes():
    fig, axes = plt.subplots(1, 2, figsize=(12, 3.9), sharey=True)
    cats = [('Piano valido', C1, 'white'), ('Consegnato, fallisce solo un vincolo hard', C4, INK),
            ('Consegnato, fallisce la commonsense', C2, INK), ('Non consegnato', PALE, INK)]
    for ax, model in zip(axes, ('qwen', 'glm')):
        ex = M['outcomes'][model]['exports']
        labels = [a for a, _ in EXPORTS][::-1]
        for i, (_, key) in enumerate(EXPORTS[::-1]):
            e = ex[key]
            vals = [e['valid'], e['failed_kind'].get('solo hard', 0), e['failed_kind'].get('commonsense', 0),
                    e['not_delivered']]
            left = 0
            for v, (_, color, tc) in zip(vals, cats):
                ax.barh(i, v, left=left, color=color, height=0.62, edgecolor='white', linewidth=1.5)
                if v >= 14:
                    ax.text(left + v / 2, i, str(v), ha='center', va='center', fontsize=8, color=tc)
                left += v
        ax.set_yticks(range(len(labels)))
        ax.set_yticklabels(labels, fontsize=9)
        ax.set_xlim(0, 308)
        ax.set_xticks([0, 50, 100, 150, 200, 250, 308])
        ax.set_xlabel('Query (su 308)')
        ax.set_title(f"TravelPlanner, {'Qwen' if model == 'qwen' else 'GLM'}: dove finiscono le 308 query",
                     loc='left')
        ax.spines[['top', 'right']].set_visible(False)
        ax.grid(axis='x', color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for _, c, _ in cats]
    fig.legend(handles, [n for n, _, _ in cats], loc='lower center', ncol=4, frameon=False, fontsize=9)
    fig.subplots_adjust(left=0.155, right=0.99, top=0.9, bottom=0.27, wspace=0.08)
    save(fig, 'travelplanner_outcomes_20261127.png')


CHECKS = [('commonsense/is_not_absent', 'Piano completo'),
          ('commonsense/is_valid_information_in_sandbox', 'Dati presenti nel database'),
          ('commonsense/is_reasonable_visiting_city', 'Città visitate coerenti'),
          ('commonsense/is_valid_transportation', 'Trasporti coerenti'),
          ('commonsense/is_valid_accommodation', 'Alloggio (notti minime)'),
          ('commonsense/is_valid_restaurants', 'Ristoranti non ripetuti'),
          ('commonsense/is_valid_attractions', 'Attrazioni non ripetute'),
          ('hard/valid_cost', 'Budget'), ('hard/valid_room_rule', 'Regole della casa'),
          ('hard/valid_room_type', 'Tipo di camera'), ('hard/valid_cuisine', 'Cucina'),
          ('hard/valid_transportation', 'Mezzo di trasporto')]


def fig_constraints():
    cols = [('LLM da solo', 'B0-initial'), ('D-fixed', 'D-fixed-initial'), ('D-chain', 'D-chain-initial'),
            ('D-chain + R5', 'D-chain-R5')]
    c = M['constraints']['qwen']
    grid = [[100 * c[k]['checks'][ck]['passed'] / c[k]['checks'][ck]['applicable'] for _, k in cols]
            for ck, _ in CHECKS]
    cmap = LinearSegmentedColormap.from_list('seq', ['#f7f6f3', '#bcd6f3', '#5a9be3', '#2a78d6', '#164a8a'])
    fig, ax = plt.subplots(figsize=(7.2, 5.4))
    norm = PowerNorm(gamma=3, vmin=0, vmax=100)   # spreads the 80-100 range, where most checks are
    ax.imshow(grid, cmap=cmap, norm=norm, aspect='auto')
    for i, row in enumerate(grid):
        for j, v in enumerate(row):
            ax.text(j, i, f'{v:.0f}', ha='center', va='center', fontsize=8.5, color='white' if norm(v) >= 0.55 else INK)
    ax.set_xticks(range(len(cols)))
    ax.set_xticklabels([f"{a}\n({c[k]['delivered']} piani)" for a, k in cols], fontsize=8.5)
    ax.set_yticks(range(len(CHECKS)))
    ax.set_yticklabels([n for _, n in CHECKS], fontsize=8.5)
    ax.axhline(6.5, color='white', linewidth=3)
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title('TravelPlanner, Qwen: controlli superati sui piani consegnati (%)\n'
                 'sopra la riga: commonsense; sotto: vincoli hard (solo dove la query li chiede)', loc='left',
                 fontsize=9.5)
    fig.subplots_adjust(left=0.3, right=0.98, top=0.88, bottom=0.11)
    save(fig, 'travelplanner_constraints_20261127.png')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    fig_outcomes()
    fig_constraints()


if __name__ == '__main__':
    main()
