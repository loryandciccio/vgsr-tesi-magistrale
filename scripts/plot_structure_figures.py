"""Thesis figures from docs/reports/structure_full_20261127.metrics.json (aggregates only, no model call).

    python3 -I -B scripts/plot_structure_figures.py
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
M = json.loads((ROOT / 'docs/reports/structure_full_20261127.metrics.json').read_text())
OUT = ROOT / 'docs/reports/figures'
# reference categorical palette, fixed order (blue, orange, aqua, yellow, magenta)
C1, C2, C3, C4, C5 = '#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4'
INK, MUTED, GRID = '#0b0b0b', '#52514e', '#e4e3df'
plt.rcParams.update({'font.size': 10, 'axes.edgecolor': MUTED, 'axes.labelcolor': INK,
                     'xtick.color': MUTED, 'ytick.color': MUTED, 'axes.titlesize': 10})


def style(ax):
    ax.spines[['top', 'right']].set_visible(False)
    ax.grid(axis='y', color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def save(fig, name, tight=True):
    if tight:
        fig.tight_layout()
    fig.savefig(OUT / name, dpi=200, metadata={'Software': None, 'Creation Time': None})
    plt.close(fig)
    print(f'docs/reports/figures/{name}')


def pooled_trip(cfg):
    tot = dict(valid=0, n=0, calls=0.0, http=0.0)
    for run in ('v1.3', 'v1.4'):
        s = M['trip']['runs'][run][cfg]
        tot['valid'] += s['valid']
        tot['n'] += s['n']
        tot['calls'] += s['calls']['total']
        tot['http'] += s['http_seconds']['total']
    return 100 * tot['valid'] / tot['n'], tot['calls'] / tot['n'], tot['http'] / tot['n']


def fig_validity_vs_cost():
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    ax = axes[0]
    pts = [('LLM da solo', 'B0-initial', C2, 'o'), ('D-chain', 'D-chain-initial', C1, 's'),
           ('D-chain + R5', 'D-chain-R5', C1, 'D'), ('D-chain + globale', 'D-chain-global', C1, 'v'),
           ('D-chain senza contesto', 'D-chain-nc-initial', MUTED, 'x')]
    for model, fill in (('qwen', True), ('glm', False)):
        ex = M['tp'][model]['exports']
        for label, key, color, mk in pts:
            s = ex[key]
            x, y = s['calls']['mean'], 100 * s['valid'] / s['n']
            if mk == 'x':
                ax.scatter(x, y, s=60, marker=mk, color=color, linewidths=1.8, zorder=3)
            else:
                ax.scatter(x, y, s=60, marker=mk, color=color if fill else 'white', edgecolors=color,
                           linewidths=1.8, zorder=3)
            if model == 'qwen':
                ax.annotate(label, (x, y), xytext=(6, -3), textcoords='offset points', fontsize=8.5, color=INK)
    ax.set_title('TravelPlanner, 308 query (pieno: Qwen, vuoto: GLM)', loc='left')
    ax.set_xlabel('Chiamate al modello per query (media)')
    ax.set_ylabel('Piani validi (%)')
    ax.set_ylim(0, 100)
    ax.set_xlim(0, 11)
    style(ax)
    ax = axes[1]
    pts = [('LLM da solo', 'main/direct/S0', C2, 'o'), ('main (struttura)', 'main/guards/S0', C1, 's'),
           ('main + Global', 'main/guards/global', C1, 'v'), ('A_greedy', 'A_greedy/guards/S0', C3, 's'),
           ('A_greedy + Global', 'A_greedy/guards/global', C3, 'v'),
           ('A_greedy + R5-P1', 'A_greedy/guards/R5-P1', C3, 'D'), ('S_search (senza LLM)', 'S_search/guards/S0', C4, 'P')]
    offsets = {'main (struttura)': (6, -12), 'main + Global': (6, 4)}
    for label, key, color, mk in pts:
        y, x, _ = pooled_trip(key)
        ax.scatter(x, y, s=60, marker=mk, color=color, edgecolors=color, zorder=3)
        ax.annotate(label, (x, y), xytext=offsets.get(label, (6, -3)), textcoords='offset points', fontsize=8.5,
                    color=INK)
    ax.set_title('Trip v1.3 + v1.4, 120 record (estrazione inclusa)', loc='left')
    ax.set_xlabel('Chiamate al modello per episodio (media)')
    ax.set_ylim(0, 105)
    ax.set_xlim(0, 20)
    style(ax)
    save(fig, 'validity_vs_cost_20261127.png')


def fig_tp_levels():
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8), sharey=True)
    series = [('LLM da solo', 'B0-initial', C2), ('D-chain', 'D-chain-initial', C3),
              ('D-chain + globale', 'D-chain-global', C4), ('D-chain + R5', 'D-chain-R5', C1)]
    levels = ('easy', 'medium', 'hard')
    names = {'easy': 'facile', 'medium': 'media', 'hard': 'difficile'}
    w = 0.2
    for ax, model in zip(axes, ('qwen', 'glm')):
        lv = M['tp'][model]['by_level']
        for k, (label, key, color) in enumerate(series):
            ys = [100 * lv[level][key]['valid'] / lv[level][key]['n'] for level in levels]
            xs = [i + (k - 1.5) * w for i in range(3)]
            ax.bar(xs, ys, width=w - 0.02, color=color, label=label)
            for x, y in zip(xs, ys):
                ax.annotate(f'{y:.0f}', (x, y), xytext=(0, 2), textcoords='offset points', ha='center',
                            fontsize=7.5, color=MUTED)
        ax.set_xticks(range(3))
        ax.set_xticklabels([f"{names[level]} ({lv[level]['B0-initial']['n']})" for level in levels])
        ax.set_title(f"TravelPlanner per difficoltà, {'Qwen' if model == 'qwen' else 'GLM'}", loc='left')
        ax.set_ylim(0, 100)
        style(ax)
    axes[0].set_ylabel('Piani validi (%)')
    axes[1].legend(frameon=False, fontsize=8.5, loc='upper right', ncol=2)
    save(fig, 'travelplanner_by_level_20261127.png')


def fig_trip_size():
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8))
    series = [('LLM da solo', 'main/direct/S0', C2, 'o', '-'), ('main', 'main/guards/S0', C1, 's', '-'),
              ('A_greedy + Global', 'A_greedy/guards/global', C3, 'v', '--'),
              ('S_search (senza LLM)', 'S_search/guards/S0', C4, 'P', ':')]
    bs = M['trip']['by_size_pooled']
    for label, key, color, mk, ls in series:
        ns = sorted(bs[key], key=int)
        xs = [int(n) for n in ns]
        axes[0].plot(xs, [100 * bs[key][n]['valid'] / bs[key][n]['n'] for n in ns], color=color, marker=mk,
                     linestyle=ls, linewidth=2, markersize=6, markeredgecolor='white', label=label)
        axes[1].plot(xs, [bs[key][n]['calls']['mean'] for n in ns], color=color, marker=mk, linestyle=ls,
                     linewidth=2, markersize=6, markeredgecolor='white', label=label)
    axes[0].set_title('Trip: piani validi per numero di città (120 record)', loc='left')
    axes[0].set_ylabel('Piani validi (%)')
    axes[0].set_ylim(0, 105)
    axes[1].set_title('Trip: chiamate per episodio (media)', loc='left')
    axes[1].set_ylabel('Chiamate')
    for ax in axes:
        ax.set_xlabel('Numero di città')
        style(ax)
    axes[0].legend(frameon=False, fontsize=8.5, loc='lower left')
    save(fig, 'trip_by_size_20261127.png')


def fig_blocks():
    tp = M['tp']['qwen']['blocks']
    tr = M['trip']['blocks_pooled_v13_v14']
    rows_tp = [('Struttura (B0 → D-chain)', 'struttura: LLM da solo -> D-chain'),
               ('Contesto tra nodi', 'contesto tra nodi: D-chain-nc -> D-chain'),
               ('Archi tra giorni (D-fixed → D-chain)', 'archi tra i giorni: D-fixed -> D-chain'),
               ('Grafo scelto dall\'LLM (D-auto)', 'grafo scelto dall LLM: D-chain -> D-auto'),
               ('Riparazione selettiva (R5)', 'riparazione selettiva: D-chain -> D-chain+R5'),
               ('Riparazione globale', 'riparazione globale: D-chain -> D-chain+globale')]
    rows_tr = [('Struttura (direct → main)', 'struttura: LLM da solo (direct) -> main guards'),
               ('Candidati vincolanti + backtracking', 'candidati vincolanti + backtracking: A_greedy -> main (guards)'),
               ('Grafo dai vincoli (chain → guards)', 'grafo dai vincoli: chain -> guards (main)'),
               ('Ricerca senza LLM (main → S_search)', 'ricerca deterministica al posto dell LLM: main -> S_search (guards)'),
               ('Riparazione selettiva (S0 debole)', 'riparazione selettiva su S0 debole: A_greedy guards S0 -> R5-P1'),
               ('Riparazione globale (S0 debole)', 'riparazione globale su S0 debole: A_greedy guards S0 -> Global')]
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.2), gridspec_kw={'wspace': 0.9})
    for ax, rows, src, n, title in ((axes[0], rows_tp, tp, 308, 'TravelPlanner, Qwen (308 query)'),
                                    (axes[1], rows_tr, tr, 120, 'Trip v1.3 + v1.4 (120 record)')):
        labels = [a for a, _ in rows][::-1]
        vals = [100 * (src[b]['valid_to'] - src[b]['valid_from']) / n for _, b in rows][::-1]
        calls = [src[b]['d_calls'] / n for _, b in rows][::-1]
        colors = [C1 if v > 0 else (C2 if v < 0 else MUTED) for v in vals]
        ax.barh(range(len(vals)), vals, color=colors, height=0.6)
        for i, (v, c) in enumerate(zip(vals, calls)):
            ax.annotate(f'{v:+.0f} pp, {c:+.1f} chiamate', (max(v, 0), i), xytext=(4, -3),
                        textcoords='offset points', fontsize=8, color=INK)
        ax.set_yticks(range(len(vals)))
        ax.set_yticklabels(labels, fontsize=8.5)
        ax.axvline(0, color=MUTED, linewidth=0.8)
        ax.set_xlim(min(-5, min(vals) - 5), 115)
        ax.set_xticks([0, 20, 40, 60, 80, 100])
        ax.set_xlabel('Piani validi in più (punti percentuali)')
        ax.set_title(title, loc='left')
        ax.spines[['top', 'right']].set_visible(False)
        ax.grid(axis='x', color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
    fig.subplots_adjust(left=0.2, right=0.98, bottom=0.14, top=0.9)
    save(fig, 'block_contributions_20261127.png', tight=False)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    fig_validity_vs_cost()
    fig_tp_levels()
    fig_trip_size()
    fig_blocks()


if __name__ == '__main__':
    main()
