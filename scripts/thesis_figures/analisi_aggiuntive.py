"""Four offline analyses added on 29/11 for the thesis: paired effect sizes, Trip validity under a lower call
limit, cost per phase. No network, no model call, no evaluator run: only saved artefacts are read.

1. Effect sizes. For every block contrast already in structure_full_20261127.metrics.json (paired counts
   both / only first / only second / neither) the difference of the two proportions of valid plans, in points,
   with the 95% interval of Newcombe (1998) for paired data, built from the Wilson intervals.
2. Trip, lower call limit. The backtracking construction stops at 40 model calls. Its prompts do not depend on
   the calls left, and the search stops at the first valid plan, so with a limit k < 40 the run would have been
   the first k calls of the recorded one (checked in gplan/planner.py: the only use of the remaining budget is
   the second request after an off-list answer, allowed when at least 2 calls are left, which never binds for
   an episode that ended within k calls). An episode is valid under the limit k if it was valid and its
   construction used at most k calls. Nothing can be said above 40.
3. Cost per phase. Calls, input tokens and HTTP seconds split into reading the request, construction and repair.
   TravelPlanner: reading = the shared prefix (interpretation and route), construction = the response files of the
   construction, repair = the cost of the arm on the plans that needed it. Trip: extraction, construction, repair
   from the call ledger. The LLM alone (TravelPlanner) answers in one call, counted as construction.

4. Published results. The comparison table with the numbers read on the sources (listed above
   tabella_letteratura); not a like-for-like comparison: models, query sets and budgets differ.

Writes docs/reports/analisi_aggiuntive_20261129.metrics.json, four tables in tesi/tabelle and two figures in
tesi/figure/grafici.

    python3 -I -B scripts/thesis_figures/analisi_aggiuntive.py
"""
import glob
import json
import math
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import analyze_structure_full as A  # noqa: E402
import stile  # noqa: E402
from stile import (B0, COSTRUZIONE, INK, MUTED, PALE, RBC, RG, RICERCA, TEXT_WIDTH_IN, assi,  # noqa: E402
                   etichetta, salva)
import tabelle_tesi as T  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

REP = stile.ROOT / 'docs/reports'
S = json.loads((REP / 'structure_full_20261127.metrics.json').read_text())
OUT_JSON = REP / 'analisi_aggiuntive_20261129.metrics.json'
SCRIPT = 'analisi_aggiuntive.py'
Z = 1.959964


# ------------------------------------------------------------------------------------------- 1. effect sizes
def wilson(k, n):
    p = k / n
    d = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / d
    h = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / d
    return c - h, c + h


def newcombe(both, only_first, only_second, neither):
    """Difference second - first of two paired proportions, with the 95% interval of Newcombe (1998),
    method 10 (Wilson score limits of each proportion combined through the phi correlation)."""
    a, b, c, d = both, only_first, only_second, neither
    n = a + b + c + d
    p1, p2 = (a + b) / n, (a + c) / n
    l1, u1 = wilson(a + b, n)
    l2, u2 = wilson(a + c, n)
    den = math.sqrt((a + b) * (c + d) * (a + c) * (b + d))
    phi = (a * d - b * c) / den if den else 0.0
    diff = p2 - p1
    lo = diff - math.sqrt(max(0.0, (p2 - l2) ** 2 - 2 * phi * (p2 - l2) * (u1 - p1) + (u1 - p1) ** 2))
    hi = diff + math.sqrt(max(0.0, (u2 - p2) ** 2 - 2 * phi * (u2 - p2) * (p1 - l1) + (p1 - l1) ** 2))
    return dict(n=n, diff_points=round(100 * diff, 2), ci95=[round(100 * lo, 2), round(100 * hi, 2)])


def copertura(reps=4000, seed=1):
    """Coverage of the paired interval by simulation, at the sample sizes of the thesis. Scenarios are
    (both, only first, only second, n): cell probabilities close to the observed contrasts, plus a sparse one."""
    import random
    rng = random.Random(seed)
    out = []
    for pa, pb, pc, n in ((0.2, 0.05, 0.45, 308), (0.6, 0.02, 0.2, 120), (0.75, 0.03, 0.04, 308), (0.1, 0.0, 0.05, 120)):
        true = pc - pb
        hit = 0
        for _ in range(reps):
            a = b = c = d = 0
            for _ in range(n):
                u = rng.random()
                if u < pa:
                    a += 1
                elif u < pa + pb:
                    b += 1
                elif u < pa + pb + pc:
                    c += 1
                else:
                    d += 1
            lo, hi = newcombe(a, b, c, d)['ci95']
            hit += lo / 100 <= true <= hi / 100
        out.append(dict(p_both=pa, p_only_first=pb, p_only_second=pc, n=n, reps=reps, coverage=round(hit / reps, 4)))
    return out


def effetti():
    out = {'tp': {}, 'trip': {}}
    for m, _ in T.MODELS:
        for label, key in T.TP_BLOCKS:
            b = S['tp'][m]['blocks'][key]
            out['tp'].setdefault(label, {})[m] = newcombe(b['both'], b['only_first'], b['only_second'], b['neither'])
    src = S['trip']['blocks_pooled_v13_v14']
    for label, key in T.TRIP_BLOCKS:
        b = src[key]
        out['trip'][label] = newcombe(b['both'], b['only_first'], b['only_second'], b['neither'])
    return out


def punti(e):
    d = e['diff_points']
    s = T.n(abs(d), 1)
    return ('$-$' if round(d, 1) < 0 else ('+' if round(d, 1) > 0 else '')) + s


def intervallo(e):
    lo, hi = e['ci95']
    return f'[{T.n(lo, 1)}; {T.n(hi, 1)}]'


def tabella_effetti(eff):
    rows = []
    for label, _ in T.TP_BLOCKS:
        c = []
        for m, _ in T.MODELS:
            e = eff['tp'][label][m]
            c += [punti(e), intervallo(e)]
        rows.append(T.riga(label, *c))
    header = (r' & \multicolumn{2}{c}{Qwen} & \multicolumn{2}{c}{GLM} \\' '\n'
              r'\cmidrule(lr){2-3}\cmidrule(l){4-5}' '\n'
              r'Blocco aggiunto & $\Delta$ (punti) & IC 95\% & $\Delta$ (punti) & IC 95\% \\')
    T.scrivi('tp_effetti', '@{}lcccc@{}', header, rows, pre=r'\setlength{\tabcolsep}{5pt}' '\n', script=SCRIPT,
             fonte='structure_full_20261127.metrics.json, tp.<modello>.blocks; differenza appaiata delle '
                   'proporzioni con intervallo di Newcombe (1998), 308 richieste')
    rows = [T.riga(label, punti(eff['trip'][label]), intervallo(eff['trip'][label])) for label, _ in T.TRIP_BLOCKS]
    header = r'Blocco aggiunto & $\Delta$ (punti) & IC 95\% \\'
    T.scrivi('trip_effetti', '@{}lcc@{}', header, rows, pre=r'\setlength{\tabcolsep}{5pt}' '\n', script=SCRIPT,
             fonte='structure_full_20261127.metrics.json, trip.blocks_pooled_v13_v14; differenza appaiata delle '
                   'proporzioni con intervallo di Newcombe (1998), 120 record')


# ---------------------------------------------------------------------------------- 2. Trip, lower call limit
LIMIT = 40
GRUPPI = (('3--5 città', range(3, 6)), ('6--7 città', range(6, 8)), ('8--10 città', range(8, 11)))


def trip_rows():
    rows = []
    for run in ('v1.3', 'v1.4'):
        rr, _ = A.trip_rows(A.TRIP_RESULTS / A.TRIP_RUNS[run])
        rows += [dict(x, run=run) for x in rr]
    return rows


def budget(rows):
    sel = [x for x in rows if x['variant'] == 'main' and x['cond'] == 'guards' and x['arm'] == 'S0']
    calls = [x['construction']['calls'] for x in sel]
    assert len(sel) == 120 and max(calls) <= LIMIT, (len(sel), max(calls))
    fails = [x for x in sel if not x['valid']]

    def curve(xs):
        return [sum(1 for x in xs if x['valid'] and x['construction']['calls'] <= k) for k in range(LIMIT + 1)]
    out = dict(n=len(sel), limit=LIMIT, valid=sum(x['valid'] for x in sel),
               curve_valid=curve(sel),
               failed_calls=sorted(x['construction']['calls'] for x in fails),
               valid_calls=dict(dist=A.dist([x['construction']['calls'] for x in sel if x['valid']]),
                                max=max(x['construction']['calls'] for x in sel if x['valid'])),
               by_size={})
    for label, rng in GRUPPI:
        xs = [x for x in sel if x['cities'] in rng]
        out['by_size'][label] = dict(n=len(xs), curve_valid=curve(xs))
    # calls saved by a lower limit: the failures stop earlier, the valid episodes above the limit are lost
    out['by_limit'] = {}
    for k in (10, 15, 20, 25, 30, 35, 40):
        spent = sum(min(c, k) for c in calls)
        out['by_limit'][str(k)] = dict(valid=out['curve_valid'][k], construction_calls=spent,
                                       calls_per_valid=round(spent / out['curve_valid'][k], 2))
    return out


def tabella_budget(b):
    rows = []
    for k in ('10', '15', '20', '25', '30', '35', '40'):
        x = b['by_limit'][k]
        per = [T.n(100 * b['by_size'][g]['curve_valid'][int(k)] / b['by_size'][g]['n']) for g, _ in GRUPPI]
        rows.append(T.riga(k, f"{x['valid']} ({T.pc(x['valid'], b['n'])}\\%)", *per,
                           T.n(x['construction_calls'] / b['n'], 1), T.n(x['calls_per_valid'], 1)))
    sizes = ' & '.join(f"{g.replace(' città', '')} ({b['by_size'][g]['n']})" for g, _ in GRUPPI)
    header = (r' & & \multicolumn{3}{c}{Validi per numero di città (\%)} & \multicolumn{2}{c}{Chiamate di costruzione} \\'
              '\n' r'\cmidrule(lr){3-5}\cmidrule(l){6-7}' '\n'
              rf'Limite & Validi (120) & {sizes} & per record & per piano valido \\')
    T.scrivi('trip_limite_chiamate', '@{}rcccccc@{}', header, rows, pre=r'\setlength{\tabcolsep}{4pt}' '\n',
             script=SCRIPT, fonte='call ledger e campaigns.json delle run principale e replica (Trip), costruzione '
                                  'con backtracking e GV, senza riparazione; ricostruzione per troncamento')


def figura_budget(b):
    W = TEXT_WIDTH_IN
    fig, ax = plt.subplots(figsize=(W, 2.7))
    ks = list(range(LIMIT + 1))
    # one hue (the construction), light to dark with the length of the trip: the groups are ordered.
    # Different line styles too, so that the groups stay apart in grey or when projected.
    styles = (('3--5 città', '#f3c75a', ':'), ('6--7 città', COSTRUZIONE, '-.'), ('8--10 città', '#8f5f00', '-'))
    for label, color, ls in styles:
        g = b['by_size'][label]
        ys = [100 * v / g['n'] for v in g['curve_valid']]
        ax.plot(ks, ys, color=color, lw=2.2, ls=ls, drawstyle='steps-post', label=f"{label.replace('--', '–')} ({g['n']} record)")
    ys = [100 * v / b['n'] for v in b['curve_valid']]
    ax.plot(ks, ys, color=INK, lw=1.2, ls='--', drawstyle='steps-post', label=f"tutti ({b['n']} record)")
    ax.set_xlim(0, LIMIT)
    ax.set_ylim(0, 102)
    ax.set_xlabel('Limite di chiamate della costruzione')
    ax.set_ylabel(r'Piani validi (\%)')
    ax.axvline(LIMIT, color=PALE, lw=0.8)
    assi(ax, 'both')
    ax.legend(loc='lower right', ncol=1)
    fig.tight_layout()
    salva(fig, 'trip_limite_chiamate.pdf')


# ------------------------------------------------------------------------------------------ 3. cost per phase
FASI = ('lettura', 'costruzione', 'riparazione')
KEYS = ('calls', 'input_tokens', 'http_seconds')


def tp_phases(model, parts):
    per = {}
    seen = set()
    for ana, raw, sha, limit in parts:
        a = json.loads((A.ROOT / ana.format(s=sha)).read_text())
        qs = a['queries'][:limit] if limit else a['queries']
        for q in qs:
            qi = q['query_index']
            if qi in seen:
                continue
            seen.add(qi)
            base = A.ROOT / raw.format(s=sha) / f'{qi:04d}'
            shared = A.from_analysis(q.get('shared_dag_prefix_cost')) if q.get('shared_dag_prefix_cost') else A.zero()
            b0 = A.from_analysis(q['conditions']['B0']['cost'])
            per.setdefault('B0-initial', []).append(dict(lettura=A.zero(), costruzione=b0, riparazione=A.zero()))
            x = q['conditions']['D-chain']
            files = A.response_cost(glob.glob(str(base / 'D-chain' / 'construction' / '**' / '*response.json'),
                                              recursive=True))
            per.setdefault('D-chain-initial', []).append(dict(lettura=shared, costruzione=files, riparazione=A.zero()))
            for arm in ('R5', 'global'):
                rep = A.from_analysis((x['arms'].get(arm) or {}).get('cost')) if x['outcome'] == 'FAIL' else A.zero()
                per.setdefault(f'D-chain-{arm}', []).append(dict(lettura=shared, costruzione=files, riparazione=rep))
    assert all(len(v) == 308 for v in per.values()), {k: len(v) for k, v in per.items()}
    return {cfg: summarize(rows) for cfg, rows in per.items()}


def summarize(rows):
    out = {}
    for f in FASI:
        out[f] = {}
        for k in KEYS:
            vals = [r[f].get(k) for r in rows]
            out[f][k] = None if any(v is None for v in vals) else round(statistics.fmean(vals), 2)
    out['n'] = len(rows)
    return out


def trip_phases(rows):
    cfgs = ('main/direct/S0', 'main/guards/S0', 'main/guards/global', 'A_greedy/guards/global', 'S_search/guards/S0')
    out = {}
    for cfg in cfgs:
        v, c, a = cfg.split('/')
        xs = [x for x in rows if x['variant'] == v and x['cond'] == c and x['arm'] == a]
        assert len(xs) == 120, (cfg, len(xs))
        out[cfg] = summarize([dict(lettura=x['extraction'], costruzione=x['construction'], riparazione=x['repair'])
                              for x in xs])
    return out


TP_FASI_ROWS = (('B0-initial', None), ('D-chain-initial', None), ('D-chain-R5', None), ('D-chain-global', None))


def cella(v, dec=1):
    return '---' if v is None else T.n(v, dec)


def tabella_fasi(ph):
    rows = []

    def linea(label, s):
        tot_s = sum(s[f]['http_seconds'] for f in FASI)
        cells = [cella(s[f]['calls']) for f in FASI] + [cella(s[f]['http_seconds'], 0) for f in FASI]
        cells.append(T.n(100 * s['costruzione']['http_seconds'] / tot_s) + r'\%' if tot_s else '---')
        return T.riga(label, *cells)
    for m, mname in T.MODELS:
        if m != 'qwen':
            rows.append(r'\addlinespace')
        rows.append(T.gruppo(f'TravelPlanner, {mname} (media su 308 richieste)', 8))
        for cfg, _ in TP_FASI_ROWS:
            rows.append(linea(stile.nome_tp(cfg), ph['tp'][m][cfg]))
    rows.append(r'\addlinespace')
    rows.append(T.gruppo('Trip, Qwen (media su 120 record)', 8))
    corti = {'main/direct/S0': 'LLM da solo', 'main/guards/S0': 'Backtracking', 'main/guards/global': 'Backtracking + RG',
             'A_greedy/guards/global': 'Greedy + RG', 'S_search/guards/S0': 'Ricerca deterministica'}
    for cfg, s in ph['trip'].items():
        rows.append(linea(corti[cfg], s))
    header = (r' & \multicolumn{3}{c}{Chiamate} & \multicolumn{3}{c}{Secondi} & Quota della \\' '\n'
              r'\cmidrule(lr){2-4}\cmidrule(lr){5-7}' '\n'
              r'Configurazione & lettura & costr. & ripar. & lettura & costr. & ripar. & costruzione \\')
    T.scrivi('costo_per_fase', '@{}lccccccc@{}', header, rows, pre=r'\setlength{\tabcolsep}{3.5pt}' '\n',
             script=SCRIPT, fonte='file delle risposte e analisi operative (TravelPlanner, 308 richieste); call ledger '
                                  'e audit delle run principale e replica (Trip); secondi HTTP di attesa del modello')


def figura_fasi(ph):
    """Seconds per query by phase. Colours follow the entity: the LLM alone answers in one call (grey), the
    construction is yellow, the repair takes the colour of its method (RBC blue, RG orange)."""
    W = TEXT_WIDTH_IN
    fig, axes = plt.subplots(1, 2, figsize=(W, 2.7), gridspec_kw=dict(width_ratios=[1, 1], wspace=0.75))
    tp = [(stile.nome_tp(c), ph['tp']['qwen'][c], c == 'B0-initial', RG if c.endswith('global') else RBC)
          for c, _ in TP_FASI_ROWS]
    trip = [(stile.nome_trip(c), ph['trip'][c], c.startswith('main/direct'), RG)
            for c in ('main/direct/S0', 'main/guards/S0', 'main/guards/global', 'A_greedy/guards/global',
                      'S_search/guards/S0')]
    for ax, title, items in ((axes[0], '(a) TravelPlanner, Qwen', tp), (axes[1], '(b) Trip, Qwen', trip)):
        items = items[::-1]
        labels = [lab.replace('costruzione con backtracking', 'backtracking').replace('costruzione greedy', 'greedy')
                  .replace('ricerca deterministica', 'ricerca') for lab, *_ in items]
        totals = []
        for i, (_, s, solo, rep) in enumerate(items):
            left = 0.0
            for f, color in (('lettura', PALE), ('costruzione', B0 if solo else COSTRUZIONE), ('riparazione', rep)):
                v = s[f]['http_seconds']
                if v:
                    ax.barh(i, v, left=left, color=color, height=0.62, edgecolor='white', linewidth=1)
                left += v
            totals.append(left)
        for i, tot in enumerate(totals):
            ax.text(tot + max(totals) * 0.02, i, T.n(tot, 0), va='center', fontsize=8, color=MUTED)
        ax.set_yticks(range(len(items)), labels)
        ax.set_xlim(0, max(totals) * 1.18)
        ax.set_xlabel('Secondi per richiesta' if 'TravelPlanner' in title else 'Secondi per record')
        assi(ax, 'x')
        etichetta(ax, title)
    from matplotlib.patches import Patch
    handles = [Patch(color=PALE, label='lettura della richiesta'), Patch(color=B0, label='risposta unica (LLM da solo)'),
               Patch(color=COSTRUZIONE, label='costruzione'), Patch(color=RBC, label='riparazione RBC'),
               Patch(color=RG, label='riparazione RG')]
    fig.legend(handles=handles, loc='lower center', ncol=3, bbox_to_anchor=(0.55, 0.0))
    fig.subplots_adjust(left=0.17, right=0.98, top=0.9, bottom=0.36)
    salva(fig, 'costo_per_fase.pdf')



# ------------------------------------------------------------------------------- 4. published results (sources)
# Each published number was read on the source on 29/11/2026 (see the comment in bibliografia.bib):
#   xie2024travelplanner  arXiv 2402.01622v4, Table 3, test, sole-planning, Direct GPT-4-Turbo: Final Pass 4.4
#   hao2024formal         arXiv 2404.11891v3, Table 1: Direct o1-preview validation 10.0; ours Claude-3 test 93.9
#   gundawar2024robust    arXiv 2405.20625v1, Table 1: LLM-Modulo [All] GPT-4-Turbo validation 20.6; at most 10 iterations
#   lee2025evolving       arXiv 2501.09891v1, Table 2: Mind Evolution Gemini 1.5 Flash, TravelPlanner test 952/1000
#                         with 167 calls; Trip test 1204/1280 with 196 calls; the TravelPlanner evaluation function is
#                         "modified from the TravelPlanner evaluation code"
#   zheng2024naturalplan  arXiv 2406.04520v1, Table 2, 5-shot, 1.600 Trip examples: Gemini 1.5 Pro 34.8, GPT-4 31.1
# Trip exact match of this thesis: the run reports of the main run and of the replication (official scorer, offline):
#   LLM alone 28 + 19, backtracking without repair 50 + 44, deterministic search 60 + 57.
QWEN, GLM = 'Qwen', 'GLM'   # full names in the settings table of chapter 4
R = r'>{\raggedright\arraybackslash}'
TP_LETT = [
    (r'LLM da solo~\cite{xie2024travelplanner}', 'GPT-4-Turbo', 'test (1.000)', '4,4', '1', 'nessuna'),
    (r'LLM da solo~\cite{hao2024formal}', 'o1-preview', 'validation (180)', '10,0', '1', 'nessuna'),
    (r'LLM-Modulo~\cite{gundawar2024robust}', 'GPT-4-Turbo', 'validation (180)', '20,6', r'$\le$ 10 cicli',
     'critici dei vincoli'),
    (r'Vincoli SMT~\cite{hao2024formal}', 'Claude-3', 'test (1.000)', '93,9', 'n.d.', 'risolutore SMT'),
    (r'Mind Evolution~\cite{lee2025evolving}', 'Gemini 1.5 Flash', 'test (1.000)', '95,2', '167',
     'derivata dal valutatore ufficiale'),
]
TRIP_LETT = [
    (r'LLM da solo~\cite{zheng2024naturalplan}', 'Gemini 1.5 Pro', '1.600', '34,8', '1', 'nessuna'),
    (r'LLM da solo~\cite{zheng2024naturalplan}', 'GPT-4', '1.600', '31,1', '1', 'nessuna'),
    (r'Mind Evolution~\cite{lee2025evolving}', 'Gemini 1.5 Flash', 'test (1.280)', '94,1', '196',
     'funzione di valutazione'),
]
TRIP_EM = {'main/direct/S0': 28 + 19, 'main/guards/S0': 50 + 44, 'S_search/guards/S0': 60 + 57}


def tabella_letteratura():
    tp = S['tp']
    rows = [T.gruppo(r'TravelPlanner, \emph{sole-planning}: \emph{Final Pass} (\%)', 6)]
    rows += [T.riga(*r) for r in TP_LETT]
    for label, m, name, key, check in (('LLM da solo (tesi)', 'qwen', QWEN, 'B0-initial', 'nessuna'),
                                       ('VGSR, GC + RBC', 'qwen', QWEN, 'D-chain-R5', 'verificatore proprio'),
                                       ('VGSR, GC + RBC', 'glm', GLM, 'D-chain-R5', 'verificatore proprio')):
        e = tp[m]['exports'][key]
        rows.append(T.riga(label, name, 'test, 3 giorni (308)', T.n(100 * e['valid'] / e['n'], 1),
                           T.n(e['calls']['mean'], 1), check))
    rows += [r'\addlinespace', T.gruppo(r'Trip: \emph{exact match} (\%)', 6)]
    rows += [T.riga(*r) for r in TRIP_LETT]
    for label, cfg, check in (('LLM da solo (tesi)', 'main/direct/S0', 'nessuna'),
                              ('VGSR, backtracking', 'main/guards/S0', 'verificatore proprio'),
                              ('VGSR, ricerca', 'S_search/guards/S0', 'verificatore proprio, senza modello')):
        n = sum(S['trip']['runs'][r][cfg]['n'] for r in ('v1.3', 'v1.4'))
        calls = sum(S['trip']['runs'][r][cfg]['calls']['total'] for r in ('v1.3', 'v1.4')) / n
        rows.append(T.riga(label, QWEN, f'{n}', T.n(100 * TRIP_EM[cfg] / n, 1), T.n(calls, 1), check))
    header = r'Metodo & Modello & Richieste & Successo & Chiamate & Verifica nel ciclo \\'
    T.scrivi('confronto_letteratura', f'@{{}}{R}p{{3.3cm}}{R}p{{2.5cm}}{R}p{{2.3cm}}rr{R}p{{2.7cm}}@{{}}', header, rows,
             pre=r'\small' '\n' r'\setlength{\tabcolsep}{3pt}' '\n', script=SCRIPT,
             fonte='cifre pubblicate lette sulle fonti il 29/11/2026 (vedi commento in analisi_aggiuntive.py e '
                   'bibliografia.bib); cifre della tesi da structure_full_20261127.metrics.json e dai report delle run Trip')

# --------------------------------------------------------------------------------------------------- main
def main():
    stile.setup()
    eff = effetti()
    rows = trip_rows()
    b = budget(rows)
    ph = dict(tp=dict(qwen=tp_phases('qwen', A.QWEN_BLOCKS), glm=tp_phases('glm', A.GLM_PARTS)),
              trip=trip_phases(rows))
    OUT_JSON.write_text(json.dumps(dict(
        note='Analisi offline del 29/11: nessuna chiamata a modelli, nessun uso del valutatore ufficiale. '
             'Solo aggregati.', effect_sizes=eff, newcombe_coverage=copertura(), trip_call_limit=b, cost_per_phase=ph),
        indent=1, ensure_ascii=False, sort_keys=True) + '\n')
    print(OUT_JSON.relative_to(stile.ROOT))
    tabella_effetti(eff)
    tabella_budget(b)
    tabella_fasi(ph)
    figura_budget(b)
    figura_fasi(ph)
    tabella_letteratura()


if __name__ == '__main__':
    main()
