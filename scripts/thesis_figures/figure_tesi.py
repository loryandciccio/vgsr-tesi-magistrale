"""The thesis figures of the 27/11 analyses, redrawn in the thesis style (vector PDF, fonts from pdflatex).

Reads only the aggregate metrics already saved (no network, no model call, no evaluator):
    docs/reports/structure_full_20261127.metrics.json
    docs/reports/thesis_tables_20261127.metrics.json
    docs/reports/thesis_extra_20261127.metrics.json
Writes into tesi/figure/grafici/ the PDFs listed in main(). Same data as scripts/plot_*.py, new style and names.

    python3 -I -B scripts/thesis_figures/figure_tesi.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stile  # noqa: E402
from stile import (B0, COMMONSENSE, COSTRUZIONE, INK, MUTED, NOMI, PALE, RB, RBC, RG, RICERCA,  # noqa: E402
                   SOLO_HARD, TEXT_WIDTH_IN, VALIDO, assi, etichetta, nome_tp, pct, salva)
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, PowerNorm  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

REP = stile.ROOT / 'docs/reports'
S = json.loads((REP / 'structure_full_20261127.metrics.json').read_text())
T = json.loads((REP / 'thesis_tables_20261127.metrics.json').read_text())
X = json.loads((REP / 'thesis_extra_20261127.metrics.json').read_text())
W = TEXT_WIDTH_IN


def segno(x, dec):
    """Signed number with decimal comma and a real minus sign."""
    s = f'{abs(x):.{dec}f}'.replace('.', ',')
    return ('$-$' if round(x, dec) < 0 else '+') + s


def trip_pooled(cfg):
    """Trip, main run and replication (v1.3 + v1.4) pooled: validity %, mean calls per episode."""
    valid = n = calls = 0
    for run in ('v1.3', 'v1.4'):
        s = S['trip']['runs'][run][cfg]
        valid += s['valid']
        n += s['n']
        calls += s['calls']['total']
    return 100 * valid / n, calls / n, n


# --------------------------------------------------------------------------------------------- validity vs cost
def validita_costo():
    fig, axes = plt.subplots(2, 1, figsize=(W, 5.3))
    ax = axes[0]
    pts = [(NOMI['B0'], 'B0-initial', B0, 'o', (6, -3)),
           (nome_tp('D-chain-nc-initial'), 'D-chain-nc-initial', B0, 'X', (8, 1)),
           (nome_tp('D-chain-initial'), 'D-chain-initial', COSTRUZIONE, 's', (0, -9)),
           (nome_tp('D-chain-global'), 'D-chain-global', RG, 'v', (6, -10)),
           (nome_tp('D-chain-R5'), 'D-chain-R5', RBC, 'D', (-6, 6))]
    for model, fill in (('qwen', True), ('glm', False)):
        ex = S['tp'][model]['exports']
        for label, key, color, mk, off in pts:
            s = ex[key]
            x, y = s['calls']['mean'], 100 * s['valid'] / s['n']
            ax.scatter(x, y, s=34, marker=mk, color=color if fill else 'white', edgecolors=color,
                       linewidths=1.2, zorder=3)
            if model == 'qwen':
                ax.annotate(label, (x, y), xytext=off, textcoords='offset points', fontsize=8, color=INK,
                            ha='right' if off[0] < 0 else ('center' if off[0] == 0 else 'left'),
                            va='bottom' if off[1] > 2 else ('top' if off[1] < -6 else 'center'))
    ax.set_xlim(0, 11)
    ax.set_ylim(-5, 100)
    ax.set_ylabel(r'Piani validi (\%)')
    ax.set_xlabel('Chiamate al modello per richiesta (media)')
    etichetta(ax, '(a) TravelPlanner, 308 richieste di tre giorni')
    leg = [Line2D([], [], marker='o', linestyle='none', color=MUTED, markersize=5, label='Qwen'),
           Line2D([], [], marker='o', linestyle='none', color=MUTED, markerfacecolor='white', markersize=5,
                  label='GLM')]
    ax.legend(handles=leg, loc='upper left', ncol=2, bbox_to_anchor=(0.0, 0.97))
    assi(ax)

    ax = axes[1]
    pts = [(NOMI['B0'], 'main/direct/S0', B0, 'o', (6, -3)),
           (NOMI['main'], 'main/guards/S0', COSTRUZIONE, 's', (6, -9)),
           (NOMI['main'] + ' + RG', 'main/guards/global', RG, 's', (6, 4)),
           (NOMI['A_greedy'], 'A_greedy/guards/S0', COSTRUZIONE, '^', (6, -3)),
           (NOMI['A_greedy'] + ' + RG', 'A_greedy/guards/global', RG, '^', (6, -3)),
           (NOMI['A_greedy'] + ' + RBC', 'A_greedy/guards/R5-P1', RBC, '^', (0, 9)),
           (NOMI['S_search'], 'S_search/guards/S0', RICERCA, 'P', (6, -3))]
    for label, key, color, mk, off in pts:
        y, x, n = trip_pooled(key)
        ax.scatter(x, y, s=34, marker=mk, color=color, edgecolors=color, linewidths=1.2, zorder=3)
        ax.annotate(label, (x, y), xytext=off, textcoords='offset points', fontsize=8, color=INK,
                    va='bottom' if off[1] > 6 else 'center',
                    ha='right' if off[0] < 0 else ('center' if off[0] == 0 else 'left'))
    ax.set_xlim(0, 20)
    ax.set_xticks(range(0, 21, 4))
    ax.set_ylim(0, 105)
    ax.set_ylabel(r'Piani validi (\%)')
    ax.set_xlabel('Chiamate al modello per record (media, estrazione inclusa)')
    etichetta(ax, f'(b) Trip, {n} record')
    assi(ax)
    fig.subplots_adjust(left=0.09, right=0.98, top=0.95, bottom=0.08, hspace=0.42)
    salva(fig, 'validita_costo.pdf')


# --------------------------------------------------------------------------------------- TravelPlanner by level
def travelplanner_difficolta():
    fig, axes = plt.subplots(1, 2, figsize=(W, 2.7), sharey=True)
    series = [(nome_tp(k), k, c) for k, c in (('B0-initial', B0), ('D-chain-initial', COSTRUZIONE),
                                              ('D-chain-global', RG), ('D-chain-R5', RBC))]
    levels = (('easy', 'facile'), ('medium', 'media'), ('hard', 'difficile'))
    w = 0.2
    for ax, model, tag in zip(axes, ('qwen', 'glm'), ('(a) Qwen', '(b) GLM')):
        lv = S['tp'][model]['by_level']
        for k, (label, key, color) in enumerate(series):
            ys = [100 * lv[lev][key]['valid'] / lv[lev][key]['n'] for lev, _ in levels]
            xs = [i + (k - 1.5) * w for i in range(3)]
            ax.bar(xs, ys, width=w - 0.03, color=color, label=label)
            for x, y in zip(xs, ys):
                ax.annotate(f'{y:.0f}', (x, y), xytext=(0, 1.5), textcoords='offset points', ha='center',
                            fontsize=6.5, color=MUTED)
        ax.set_xticks(range(3))
        ax.set_xticklabels([f"{it}\n{lv[lev]['B0-initial']['n']} richieste" for lev, it in levels])
        ax.set_ylim(0, 100)
        etichetta(ax, tag)
        assi(ax)
    axes[0].set_ylabel(r'Piani validi (\%)')
    h, lab = axes[0].get_legend_handles_labels()
    fig.legend(h, lab, loc='upper center', ncol=4, bbox_to_anchor=(0.5, 1.0))
    fig.subplots_adjust(left=0.085, right=0.99, top=0.80, bottom=0.16, wspace=0.06)
    salva(fig, 'travelplanner_difficolta.pdf')


# ------------------------------------------------------------------------------------------------ Trip by size
def trip_dimensione():
    fig, axes = plt.subplots(1, 2, figsize=(W, 2.95))
    series = [(NOMI['B0'], 'main/direct/S0', B0, 'o', '-'), (NOMI['main'], 'main/guards/S0', COSTRUZIONE, 's', '-'),
              (NOMI['A_greedy'] + ' + RG', 'A_greedy/guards/global', RG, '^', '--'),
              (NOMI['S_search'], 'S_search/guards/S0', RICERCA, 'P', ':')]
    bs = S['trip']['by_size_pooled']
    for label, key, color, mk, ls in series:
        ns = sorted(bs[key], key=int)
        xs = [int(n) for n in ns]
        kw = dict(color=color, marker=mk, linestyle=ls, linewidth=1.6, markersize=4.5, markeredgecolor='white',
                  markeredgewidth=0.6, label=label)
        axes[0].plot(xs, [100 * bs[key][n]['valid'] / bs[key][n]['n'] for n in ns], **kw)
        axes[1].plot(xs, [bs[key][n]['calls']['mean'] for n in ns], **kw)
    ns = sorted(bs['main/guards/S0'], key=int)
    for ax in axes:
        ax.set_xticks([int(n) for n in ns])
        ax.set_xlabel('Città del viaggio')
        assi(ax)
    axes[0].set_ylim(-3, 105)
    axes[0].set_ylabel(r'Piani validi (\%)')
    axes[1].set_ylabel('Chiamate per record (media)')
    axes[1].set_ylim(bottom=0)
    etichetta(axes[0], '(a) Validità')
    etichetta(axes[1], '(b) Costo')
    h, lab = axes[0].get_legend_handles_labels()
    fig.legend(h, lab, loc='upper center', ncol=2, bbox_to_anchor=(0.5, 1.0), handlelength=2.6)
    fig.subplots_adjust(left=0.085, right=0.99, top=0.76, bottom=0.15, wspace=0.28)
    salva(fig, 'trip_dimensione.pdf')


# --------------------------------------------------------------------------------------------- block contributions
def contributi_blocchi():
    tp = S['tp']['qwen']['blocks']
    tr = S['trip']['blocks_pooled_v13_v14']
    rows_tp = [('Struttura (LLM da solo → GC)', 'struttura: LLM da solo -> D-chain', COSTRUZIONE),
               ('Contesto fra i nodi', 'contesto tra nodi: D-chain-nc -> D-chain', COSTRUZIONE),
               ('Archi fra i giorni (GI → GC)', 'archi tra i giorni: D-fixed -> D-chain', COSTRUZIONE),
               ('Grafo scelto dal modello (GC → GM)', 'grafo scelto dall LLM: D-chain -> D-auto', COSTRUZIONE),
               ('Riparazione RBC', 'riparazione selettiva: D-chain -> D-chain+R5', RBC),
               ('Riparazione RG', 'riparazione globale: D-chain -> D-chain+globale', RG)]
    rows_tr = [('Struttura (LLM da solo → costruzione)', 'struttura: LLM da solo (direct) -> main guards', COSTRUZIONE),
               ('Candidati vincolanti e backtracking',
                'candidati vincolanti + backtracking: A_greedy -> main (guards)', COSTRUZIONE),
               ('Grafo dai vincoli (GC → GV)', 'grafo dai vincoli: chain -> guards (main)', COSTRUZIONE),
               ('Ricerca al posto dell\'LLM',
                'ricerca deterministica al posto dell LLM: main -> S_search (guards)', RICERCA),
               ('Riparazione RBC (costruzione greedy)',
                'riparazione selettiva su S0 debole: A_greedy guards S0 -> R5-P1', RBC),
               ('Riparazione RG (costruzione greedy)',
                'riparazione globale su S0 debole: A_greedy guards S0 -> Global', RG)]
    fig, axes = plt.subplots(2, 1, figsize=(W, 4.6))
    for ax, rows, src, n, tag in ((axes[0], rows_tp, tp, 308, '(a) TravelPlanner, Qwen, 308 richieste'),
                                  (axes[1], rows_tr, tr, 120, '(b) Trip, 120 record')):
        rows = rows[::-1]
        vals = [100 * (src[b]['valid_to'] - src[b]['valid_from']) / n for _, b, _ in rows]
        calls = [src[b]['d_calls'] / n for _, b, _ in rows]
        ax.barh(range(len(rows)), vals, color=[c for _, _, c in rows], height=0.62)
        for i, (v, c) in enumerate(zip(vals, calls)):
            ax.annotate(f'{segno(v, 0)} punt{"o" if round(abs(v)) == 1 else "i"}, {segno(c, 1)} chiamate', (max(v, 0), i), xytext=(4, 0),
                        textcoords='offset points', fontsize=7.5, color=INK, va='center')
        ax.set_yticks(range(len(rows)))
        ax.set_yticklabels([a for a, _, _ in rows])
        ax.axvline(0, color=MUTED, linewidth=0.6)
        ax.set_xlim(min(-5, min(vals) - 5), 128)
        ax.set_xticks(range(0, 101, 20))
        ax.spines['bottom'].set_bounds(ax.get_xlim()[0], 100)
        etichetta(ax, tag, x=-0.0)
        assi(ax, griglia='x')
        ax.tick_params(axis='y', length=0)
    axes[1].set_xlabel('Piani validi in più aggiungendo il blocco (punti percentuali)')
    fig.subplots_adjust(left=0.37, right=0.99, top=0.94, bottom=0.09, hspace=0.38)
    salva(fig, 'contributi_blocchi.pdf')


# ----------------------------------------------------------------------------------- repair curves, both benchmarks
def curve_riparazione():
    grid = [str(g) for g in T['grid_calls'] if g <= 12]
    xs = [int(g) for g in grid]
    tp = T['travelplanner']['a1_repair_curves']['D-chain']
    trip = T['trip_a1_repair_curves']
    n_tp = tp['R5']['eligible']

    def pooled(arm):
        rows = [trip[r]['A_greedy/guards'][arm] for r in ('v1.3', 'v1.4')]
        n = sum(r['to_repair'] for r in rows)
        return n, [100 * sum(r['saved_within_calls'][g] for r in rows) / n for g in grid]

    n_tr, trip_rbc = pooled('R5-P1')
    _, trip_rg = pooled('global')
    panels = [(f'(a) TravelPlanner, GC, {n_tp} piani',
               {'R5': [100 * tp['R5']['saved_within_calls'][g] / n_tp for g in grid],
                'global': [100 * tp['global']['saved_within_calls'][g] / n_tp for g in grid]}),
              (f'(b) Trip, {NOMI["A_greedy"]}, {n_tr} piani', {'R5': trip_rbc, 'global': trip_rg})]
    style = {'R5': dict(color=RBC, linestyle='-', marker='o', label='RBC: selettiva per beneficio/costo'),
             'global': dict(color=RG, linestyle='--', marker='s', label='RG: globale')}
    fig, axes = plt.subplots(1, 2, figsize=(W, 2.6), sharey=True)
    for ax, (tag, series) in zip(axes, panels):
        for arm in ('R5', 'global'):
            ys = series[arm]
            ax.plot(xs, ys, linewidth=1.6, markersize=3.8, markeredgecolor='white', markeredgewidth=0.6,
                    **style[arm])
            ax.annotate(pct(ys[-1]), (xs[-1], ys[-1]), xytext=(0, 4), textcoords='offset points', ha='center',
                        va='bottom', fontsize=8, color=INK)
        ax.set_xlim(0.5, 12.6)
        ax.set_xticks(xs)
        ax.set_ylim(-2, 100)
        ax.set_yticks(range(0, 101, 20))
        ax.set_xlabel('Chiamate di riparazione spese, al più')
        etichetta(ax, tag)
        assi(ax)
    axes[0].set_ylabel(r'Piani salvati (\%)')
    h, lab = axes[0].get_legend_handles_labels()
    fig.legend(h, lab, loc='upper center', ncol=2, bbox_to_anchor=(0.5, 1.0), handlelength=2.6)
    fig.subplots_adjust(left=0.085, right=0.985, top=0.80, bottom=0.17, wspace=0.08)
    salva(fig, 'curve_riparazione.pdf')


# ------------------------------------------------------------------------------- TravelPlanner: outcomes, constraints
EXPORTS = [(nome_tp(k), k) for k in ('B0-initial', 'D-fixed-initial', 'D-chain-nc-initial', 'D-chain-initial',
                                     'D-chain-global', 'D-chain-R5')]


def travelplanner_esiti():
    fig, axes = plt.subplots(2, 1, figsize=(W, 4.3), sharex=True)
    cats = [('Piano valido', VALIDO, 'white'), ('Consegnato, viola solo vincoli \\emph{hard}', SOLO_HARD, INK),
            ('Consegnato, viola vincoli \\emph{commonsense}', COMMONSENSE, 'white'), ('Non consegnato', PALE, INK)]
    for ax, model, tag in zip(axes, ('qwen', 'glm'), ('(a) Qwen', '(b) GLM')):
        ex = X['outcomes'][model]['exports']
        for i, (_, key) in enumerate(EXPORTS[::-1]):
            e = ex[key]
            vals = [e['valid'], e['failed_kind'].get('solo hard', 0), e['failed_kind'].get('commonsense', 0),
                    e['not_delivered']]
            assert sum(vals) == 308, (model, key, vals)
            left = 0
            for v, (_, color, tc) in zip(vals, cats):
                ax.barh(i, v, left=left, color=color, height=0.66, edgecolor='white', linewidth=1.0)
                if v >= 16:
                    ax.text(left + v / 2, i, str(v), ha='center', va='center', fontsize=7.5, color=tc)
                left += v
        ax.set_yticks(range(len(EXPORTS)))
        ax.set_yticklabels([a for a, _ in EXPORTS[::-1]])
        ax.set_xlim(0, 308)
        ax.set_xticks([0, 50, 100, 150, 200, 250, 308])
        ax.tick_params(axis='y', length=0)
        etichetta(ax, tag)
        assi(ax, griglia=None)
    axes[1].set_xlabel('Richieste (su 308)')
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for _, c, _ in cats]
    fig.legend(handles, [nm for nm, _, _ in cats], loc='upper center', ncol=2, bbox_to_anchor=(0.5, 1.0))
    fig.subplots_adjust(left=0.22, right=0.985, top=0.86, bottom=0.09, hspace=0.25)
    salva(fig, 'travelplanner_esiti.pdf')


CHECKS = [('commonsense/is_not_absent', 'Piano completo'),
          ('commonsense/is_valid_information_in_sandbox', 'Dati presenti nel database'),
          ('commonsense/is_reasonable_visiting_city', 'Città visitate coerenti'),
          ('commonsense/is_valid_transportation', 'Trasporti coerenti'),
          ('commonsense/is_valid_accommodation', 'Alloggio (notti minime)'),
          ('commonsense/is_valid_restaurants', 'Ristoranti non ripetuti'),
          ('commonsense/is_valid_attractions', 'Attrazioni non ripetute'),
          ('hard/valid_cost', 'Budget'), ('hard/valid_room_rule', 'Regole della casa'),
          ('hard/valid_room_type', 'Tipo di stanza'), ('hard/valid_cuisine', 'Cucina'),
          ('hard/valid_transportation', 'Mezzo di trasporto')]


def travelplanner_vincoli():
    cols = [(nome_tp(k), k) for k in ('B0-initial', 'D-fixed-initial', 'D-chain-initial', 'D-chain-R5')]
    c = X['constraints']['qwen']
    grid = [[100 * c[k]['checks'][ck]['passed'] / c[k]['checks'][ck]['applicable'] for _, k in cols]
            for ck, _ in CHECKS]
    cmap = LinearSegmentedColormap.from_list('seq', ['#f7f6f3', '#bcd6f3', '#5a9be3', '#2a78d6', '#164a8a'])
    norm = PowerNorm(gamma=3, vmin=0, vmax=100)   # spreads the 80-100 range, where most checks are
    fig, ax = plt.subplots(figsize=(0.82 * W, 4.0))
    ax.imshow(grid, cmap=cmap, norm=norm, aspect='auto')
    for i, row in enumerate(grid):
        for j, v in enumerate(row):
            ax.text(j, i, f'{v:.0f}', ha='center', va='center', fontsize=8,
                    color='white' if norm(v) >= 0.55 else INK)
    ax.set_xticks(range(len(cols)))
    ax.set_xticklabels([f"{a}\n{c[k]['delivered']} piani" for a, k in cols])
    ax.xaxis.tick_top()
    ax.set_yticks(range(len(CHECKS)))
    ax.set_yticklabels([nm for _, nm in CHECKS])
    ax.axhline(6.5, color='white', linewidth=3)
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    fig.subplots_adjust(left=0.37, right=0.99, top=0.88, bottom=0.02)
    for y0, y1, nome in ((-0.5, 6.5, '\\emph{commonsense}'), (6.5, 11.5, 'vincoli \\emph{hard}')):
        mid = ax.transData.transform((0, (y0 + y1) / 2))[1]
        fig.text(0.02, fig.transFigure.inverted().transform((0, mid))[1], nome, rotation=90, ha='center',
                 va='center', fontsize=8, color=MUTED)
    salva(fig, 'travelplanner_vincoli.pdf')


def main():
    stile.setup()
    validita_costo()
    travelplanner_difficolta()
    trip_dimensione()
    contributi_blocchi()
    curve_riparazione()
    travelplanner_esiti()
    travelplanner_vincoli()


if __name__ == '__main__':
    main()
