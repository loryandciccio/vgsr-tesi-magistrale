"""The thesis tables, written as booktabs tabulars from the aggregate metrics already saved.

Reads only (no network, no model call, no evaluator):
    docs/reports/structure_full_20261127.metrics.json
    docs/reports/thesis_tables_20261127.metrics.json
    docs/reports/thesis_extra_20261127.metrics.json
Writes tesi/tabelle/<name>.tex, one tabular per file (caption and label stay in the thesis source).
Numbers use the decimal comma; names follow stile.NOMI (code names only in the appendix table).

    python3 -I -B scripts/thesis_figures/tabelle_tesi.py
"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stile import NOMI, RUN, ROOT, nome_tp, nome_trip  # noqa: E402

REP = ROOT / 'docs/reports'
OUT = ROOT / 'tesi/tabelle'
S = json.loads((REP / 'structure_full_20261127.metrics.json').read_text())
T = json.loads((REP / 'thesis_tables_20261127.metrics.json').read_text())
X = json.loads((REP / 'thesis_extra_20261127.metrics.json').read_text())
MODELS = (('qwen', 'Qwen'), ('glm', 'GLM'))
RUNS = ('v1.3', 'v1.4')


# ------------------------------------------------------------------------------------------------ formatting
def n(x, dec=0):
    """Number with decimal comma and dot for thousands; a dash when the value is undefined (e.g. no valid plan)."""
    if x is None:
        return '---'
    if dec == 0:
        s = f'{round(x):,}'.replace(',', '.')
    else:
        s = f'{x:,.{dec}f}'.replace(',', '_').replace('.', ',').replace('_', '.')
    return s.replace('-', '$-$')


def pc(num, den, dec=0):
    return n(100 * num / den, dec)


def pval(p):
    if p >= 0.9995:
        return '1'
    if p >= 0.001:
        return n(p, 3)
    m, e = f'{p:.1e}'.split('e')
    return f'${m.replace(".", "{,}")}\\cdot 10^{{{int(e)}}}$'


def wilson(k, total, z=1.959964):
    p = k / total
    d = 1 + z * z / total
    c = (p + z * z / (2 * total)) / d
    h = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / d
    return c - h, c + h


def ic(k, total):
    lo, hi = wilson(k, total)
    return f'[{n(100 * lo)}; {n(100 * hi)}]'


def gruppo(testo, cols):
    return rf'\multicolumn{{{cols}}}{{@{{}}l}}{{\emph{{{testo}}}}} \\'


def scrivi(nome, colspec, header, rows, fonte, pre='', script='tabelle_tesi.py'):
    body = '\n'.join(rows)
    tex = (f'% Generato da scripts/thesis_figures/{script}: non modificare a mano.\n'
           f'% Fonte: {fonte}\n'
           f'{pre}\\begin{{tabular}}{{{colspec}}}\n\\toprule\n{header}\n\\midrule\n{body}\n\\bottomrule\n\\end{{tabular}}\n')
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f'{nome}.tex').write_text(tex)
    print(f'tesi/tabelle/{nome}.tex')


def riga(*cells):
    cells = [str(c).replace('→', r'$\to$') for c in cells]
    if cells and cells[0][:1].islower():
        cells[0] = cells[0][0].upper() + cells[0][1:]
    return ' & '.join(cells) + r' \\'


# ---------------------------------------------------------------------------------------- TravelPlanner names
TP_BUILD = ['D-fixed-nc-initial', 'D-fixed-initial', 'D-chain-nc-initial', 'D-chain-initial', 'D-auto-initial']
TP_REPAIR = [f'{g}-{c}' for g in ('D-chain', 'D-auto') for c in ('R1', 'R2', 'R4', 'R5', 'global')]
TP_NAME = {k: nome_tp(k) for k in ['B0-initial'] + TP_BUILD + TP_REPAIR}


def tp_risultati():
    """Main TravelPlanner table: valid plans and calls per query, both models, all 16 configurations."""
    def cells(key):
        out = []
        for m, _ in MODELS:
            e = S['tp'][m]['exports'][key]
            out += [n(e['valid']), pc(e['valid'], e['n']), n(e['calls']['mean'], 1)]
        return out
    best = {m: max(S['tp'][m]['exports'][k]['valid'] for k in ['B0-initial'] + TP_BUILD + TP_REPAIR) for m, _ in MODELS}

    def bold(key):
        c = cells(key)
        for i, (m, _) in enumerate(MODELS):
            if S['tp'][m]['exports'][key]['valid'] == best[m]:
                c[3 * i] = rf'\textbf{{{c[3 * i]}}}'
                c[3 * i + 1] = rf'\textbf{{{c[3 * i + 1]}}}'
        return c
    rows = [riga(TP_NAME['B0-initial'], *bold('B0-initial')), gruppo('Solo costruzione', 7)]
    rows += [riga(TP_NAME[k], *bold(k)) for k in TP_BUILD]
    rows += [gruppo('Costruzione e riparazione', 7)] + [riga(TP_NAME[k], *bold(k)) for k in TP_REPAIR]
    header = (r' & \multicolumn{3}{c}{Qwen} & \multicolumn{3}{c}{GLM} \\' '\n'
              r'\cmidrule(lr){2-4}\cmidrule(l){5-7}' '\n'
              r'Configurazione & Validi & \% & Chiamate & Validi & \% & Chiamate \\')
    scrivi('tp_risultati', '@{}lrrrrrr@{}', header, rows, 'structure_full_20261127.metrics.json, tp.<modello>.exports')


def tp_risultati_completi():
    """Appendix: delivered plans and calls per valid plan for all 16 configurations, both models."""
    keys = ['B0-initial'] + TP_BUILD + TP_REPAIR
    rows = []
    for k in keys:
        c = []
        for m, _ in MODELS:
            e = S['tp'][m]['exports'][k]
            c += [n(e['valid']), n(e['delivered']), n(e['calls']['mean'], 1), n(e['calls_per_valid'], 1)]
        rows.append(riga(TP_NAME[k], *c))
    header = (r' & \multicolumn{4}{c}{Qwen} & \multicolumn{4}{c}{GLM} \\' '\n'
              r'\cmidrule(lr){2-5}\cmidrule(l){6-9}' '\n'
              r'Configurazione & Validi & Cons. & Chiam. & Per val. & Validi & Cons. & Chiam. & Per val. \\')
    scrivi('tp_risultati_completi', '@{}lrrrrrrrr@{}', header, rows, pre=r'\setlength{\tabcolsep}{4pt}' '\n', fonte=
           'structure_full_20261127.metrics.json, tp.<modello>.exports')


def tp_metriche_standard():
    keys = ['B0-initial', 'D-chain-initial', 'D-chain-global', 'D-chain-R5', 'D-auto-R5']
    cols = ('delivery', 'commonsense_micro', 'commonsense_macro', 'hard_micro', 'hard_macro', 'final_pass')
    rows = []
    for m, nome in MODELS:
        rows.append(gruppo(nome, 7))
        for k in keys:
            e = X['standard_metrics'][m][k]
            rows.append(riga(TP_NAME[k], *[n(100 * e[c], 1) for c in cols]))
    header = (r' & & \multicolumn{2}{c}{\emph{Commonsense}} & \multicolumn{2}{c}{\emph{Hard}} & \\' '\n'
              r'\cmidrule(lr){3-4}\cmidrule(lr){5-6}' '\n'
              r'Configurazione & \emph{Delivery} & micro & macro & micro & macro & \emph{Final Pass} \\')
    scrivi('tp_metriche_standard', '@{}lrrrrrr@{}', header, rows,
           'thesis_extra_20261127.metrics.json, standard_metrics (valutatore ufficiale, 308 richieste)')


# -------------------------------------------------------------------------------------------- blocks (paired)
TP_BLOCKS = [('Struttura', 'struttura: LLM da solo -> D-chain'),
             ('Contesto, in GC', 'contesto tra nodi: D-chain-nc -> D-chain'),
             ('Contesto, in GI', 'contesto senza archi: D-fixed-nc -> D-fixed'),
             ('Archi fra i giorni', 'archi tra i giorni: D-fixed -> D-chain'),
             ('GM al posto di GC', 'grafo scelto dall LLM: D-chain -> D-auto'),
             ('Riparazione RBC', 'riparazione selettiva: D-chain -> D-chain+R5'),
             ('Riparazione RG', 'riparazione globale: D-chain -> D-chain+globale'),
             ('RBC al posto di RG', 'selettiva contro globale: globale -> R5'),
             ('RBC al posto di RB', 'R4 contro R5'),
             ('RBC al posto di RS', 'R1 contro R5'),
             ('Sistema intero', 'intero sistema: LLM da solo -> D-chain+R5')]


def blocco(b, den):
    return [f"{n(b['valid_from'])} → {n(b['valid_to'])}", f"{b['only_second']}–{b['only_first']}", pval(b['p']),
            n(b['d_calls'] / den, 1).replace('$-$', '$-$') if b['d_calls'] < 0 else '+' + n(b['d_calls'] / den, 1)]


def tp_blocchi():
    rows = []
    for label, key in TP_BLOCKS:
        c = []
        for m, _ in MODELS:
            c += blocco(S['tp'][m]['blocks'][key], 308)[:3]
        rows.append(riga(label, *c))
    header = (r' & \multicolumn{3}{c}{Qwen} & \multicolumn{3}{c}{GLM} \\' '\n'
              r'\cmidrule(lr){2-4}\cmidrule(l){5-7}' '\n'
              r'Blocco aggiunto & Validi & Vinte–perse & $p$ & Validi & Vinte–perse & $p$ \\')
    scrivi('tp_blocchi', '@{}lcccccc@{}', header, rows, pre=r'\small' '\n' r'\setlength{\tabcolsep}{4pt}' '\n', fonte=
           'structure_full_20261127.metrics.json, tp.<modello>.blocks (test dei segni esatto, bilaterale)')


TRIP_BLOCKS = [('Struttura (LLM da solo → costruzione)', 'struttura: LLM da solo (direct) -> main guards'),
               ('Candidati vincolanti e backtracking', 'candidati vincolanti + backtracking: A_greedy -> main (guards)'),
               ('GV al posto di GC', 'grafo dai vincoli: chain -> guards (main)'),
               ("Ricerca al posto dell'LLM", 'ricerca deterministica al posto dell LLM: main -> S_search (guards)'),
               ("RG sull'LLM da solo", 'riparazione globale dell LLM da solo: direct S0 -> Global'),
               ('RG sulla costruzione greedy', 'riparazione globale su S0 debole: A_greedy guards S0 -> Global'),
               ('RBC sulla costruzione greedy', 'riparazione selettiva su S0 debole: A_greedy guards S0 -> R5-P1'),
               ('RG sulla costruzione con backtracking', 'riparazione globale su S0 forte: main guards S0 -> Global'),
               ('RBC sulla costruzione con backtracking', 'riparazione selettiva su S0 forte: main guards S0 -> R5-P1'),
               ('RG al posto di RBC (costruzione greedy)', 'selettiva contro globale (A_greedy guards): R5-P1 -> Global'),
               ('Sistema intero', 'intero sistema: LLM da solo -> main guards + Global')]


def trip_blocchi():
    src = S['trip']['blocks_pooled_v13_v14']
    rows = [riga(label, *blocco(src[key], src[key]['n'])) for label, key in TRIP_BLOCKS]
    header = r'Blocco aggiunto & Validi & Vinte–perse & $p$ & $\Delta$ chiamate \\'
    scrivi('trip_blocchi', '@{}lcccr@{}', header, rows, pre=r'\small' '\n' r'\setlength{\tabcolsep}{5pt}' '\n', fonte=
           'structure_full_20261127.metrics.json, trip.blocks_pooled_v13_v14 (120 record, test dei segni esatto)')


# ------------------------------------------------------------------------------------------------- Trip results
TRIP_ROWS = [(NOMI['B0'], 'main/direct/S0'), (NOMI['B0'] + ' + RG', 'main/direct/global'), None,
             (NOMI['main'], 'main/guards/S0'), ('\\quad + RB', 'main/guards/R4-P0'), ('\\quad + RBC', 'main/guards/R5-P1'),
             ('\\quad + RG', 'main/guards/global'), (NOMI['main'] + ', con GC', 'main/chain/S0'), None,
             (NOMI['A_greedy'], 'A_greedy/guards/S0'), ('\\quad + RB', 'A_greedy/guards/R4-P0'),
             ('\\quad + RBC', 'A_greedy/guards/R5-P1'), ('\\quad + RG', 'A_greedy/guards/global'), None,
             (NOMI['S_search'], 'S_search/guards/S0')]


def trip_risultati():
    rows = []
    for item in TRIP_ROWS:
        if item is None:
            rows.append(r'\addlinespace')
            continue
        label, key = item
        v = [S['trip']['runs'][r][key]['valid'] for r in RUNS]
        tot = sum(S['trip']['runs'][r][key]['n'] for r in RUNS)
        rows.append(riga(label, *[n(x) for x in v], n(sum(v)), pc(sum(v), tot), ic(sum(v), tot)))
    header = (r' & Principale & Replica & \multicolumn{3}{c}{Totale} \\' '\n'
              r'\cmidrule(l){4-6}' '\n'
              r'Configurazione & (60) & (60) & (120) & \% & IC 95\% \\')
    scrivi('trip_risultati', '@{}lrrrrc@{}', header, rows,
           'structure_full_20261127.metrics.json, trip.runs v1.3 = run principale, v1.4 = replica (kernel_pass con export valido); IC di Wilson')


# Appendix E: every Trip configuration, per run and graph: valid plans (calls per record, extraction included).
TRIP_COMPLETA = [(NOMI['B0'], 'main', 'direct', 'S0'), ('\\quad + RG', 'main', 'direct', 'global'), None]
for _c in ('main', 'A_greedy'):
    TRIP_COMPLETA += [(NOMI[_c], _c, None, 'S0'), ('\\quad + RB', _c, None, 'R4-P0'),
                      ('\\quad + RBC', _c, None, 'R5-P1'), ('\\quad + RG', _c, None, 'global'), None]
TRIP_COMPLETA.append((NOMI['S_search'], 'S_search', None, 'S0'))  # every plan is valid: no repair runs
TRIP_COLONNE = [('v1.1', 'guards'), ('v1.3', 'guards'), ('v1.3', 'chain'), ('v1.4', 'guards'), ('v1.4', 'chain')]


def trip_completa():
    rows = []
    for item in TRIP_COMPLETA:
        if item is None:
            rows.append(r'\addlinespace')
            continue
        label, cos, graph, arm = item
        cells = []
        for run, g in TRIP_COLONNE:
            if graph == 'direct' and g == 'chain':
                cells.append('')
                continue
            key = f'{cos}/{graph or g}/{arm}'
            m = S['trip']['runs'][run].get(key)
            cells.append('---' if m is None else f"{n(m['valid'])} ({n(m['calls']['mean'], 1)})")
        rows.append(riga(label, *cells))
    header = (r' & Pilota & \multicolumn{2}{c}{Principale} & \multicolumn{2}{c}{Replica} \\' '\n'
              r'\cmidrule(lr){2-2}\cmidrule(lr){3-4}\cmidrule(l){5-6}' '\n'
              r'Configurazione & GV (30) & GV (60) & GC (60) & GV (60) & GC (60) \\')
    scrivi('trip_completa', '@{}lccccc@{}', header, rows,
           'structure_full_20261127.metrics.json, trip.runs v1.1 = pilota, v1.3 = principale, v1.4 = replica; '
           'valid (kernel_pass con export valido) e calls.mean')


BT, LS = 'Backtracking', 'LLM da solo'
TRIP_TESTS = [
    ('Struttura contro il modello da solo', [
        (BT, LS, 'B0 (main/direct S0) vs main/guards S0', True),
        (BT + ' + RG', LS, 'B0 vs main/guards Global', True),
        (BT + ' + RG', LS + ' + RG', 'B0 Global vs main/guards Global', True)]),
    ('Altre scelte di costruzione', [
        ('Ricerca deterministica', BT, 'main/guards S0 vs S_search/guards S0', True),
        ('GV', 'GC', 'main/guards vs main/chain S0', False)]),
    ('Riparazione sulla costruzione greedy', [
        ('RG', 'RBC', 'A_greedy/guards Global vs R5-P1', False),
        ('RG', 'RB', 'A_greedy/guards Global vs R4-P0', False),
        ('RG, con GC', 'RBC, con GC', 'A_greedy/chain Global vs R5-P1', False),
        ('RG, con GC', 'RB, con GC', 'A_greedy/chain Global vs R4-P0', False)]),
    ('Riparazione sulla costruzione con backtracking', [
        ('RG', 'RBC', 'main/guards Global vs R5-P1', False),
        ('RG', 'RB', 'main/guards Global vs R4-P0', False)])]


def trip_test_appaiati():
    """Wins of the first configuration against the second; the source lists them as (first, second)."""
    rows = []
    for titolo, tests in TRIP_TESTS:
        rows.append(gruppo(titolo, 7))
        for primo, secondo, key, swap in tests:
            t = T['trip_a3_pooled']['paired_sign_tests'][key]
            win, lose = (t['only_second'], t['only_first']) if swap else (t['only_first'], t['only_second'])
            rows.append(riga(r'\quad ' + primo, secondo, win, lose, t['both'], t['neither'], pval(t['p'])))
    header = r'Primo & Secondo & Solo 1\textsuperscript{o} & Solo 2\textsuperscript{o} & Entrambi & Nessuno & $p$ \\'
    scrivi('trip_test_appaiati', '@{}llrrrrr@{}', header, rows, pre=r'\small' '\n' r'\setlength{\tabcolsep}{3pt}' '\n',
           fonte='thesis_tables_20261127.metrics.json, trip_a3_pooled.paired_sign_tests (v1.3 + v1.4, 120 record)')


# --------------------------------------------------------------------------------------------------------- costs
def costi():
    rows = []
    for m, nome in MODELS:
        rows.append(gruppo(f'TravelPlanner, {nome} (308 richieste)', 6))
        for k in ('B0-initial', 'D-chain-initial', 'D-chain-global', 'D-chain-R5'):
            e = S['tp'][m]['exports'][k]
            rows.append(riga(TP_NAME[k], n(e['calls']['mean'], 1), n(e['calls_per_valid'], 1),
                             n(e['input_tokens']['mean'] / 1000, 1), n(e['output_tokens']['mean'] / 1000, 2),
                             n(e['http_seconds']['mean'], 1)))
    rows.append(gruppo('Trip, run principale e replica (120 record, estrazione inclusa)', 6))
    for label, key in ((NOMI['B0'], 'main/direct/S0'), (NOMI['main'], 'main/guards/S0'),
                       (NOMI['main'] + ' + RG', 'main/guards/global'), (NOMI['A_greedy'] + ' + RG', 'A_greedy/guards/global'),
                       (NOMI['S_search'], 'S_search/guards/S0')):
        rs = [S['trip']['runs'][r][key] for r in RUNS]
        tot = sum(r['n'] for r in rs)
        valid = sum(r['valid'] for r in rs)
        f = {k: sum(r[k]['total'] for r in rs) for k in ('calls', 'input_tokens', 'output_tokens', 'http_seconds')}
        rows.append(riga(label, n(f['calls'] / tot, 1), n(f['calls'] / valid, 1), n(f['input_tokens'] / tot / 1000, 1),
                         n(f['output_tokens'] / tot / 1000, 2), n(f['http_seconds'] / tot, 1)))
    header = (r' & \multicolumn{2}{c}{Chiamate} & \multicolumn{2}{c}{Token (migliaia)} & Secondi \\' '\n'
              r'\cmidrule(lr){2-3}\cmidrule(lr){4-5}' '\n'
              r'Configurazione & per richiesta & per valido & input & output & medi \\')
    scrivi('costi', '@{}lrrrrr@{}', header, rows,
           'structure_full_20261127.metrics.json; token e secondi riportati dal server, tentativo riuscito',
           pre=r'\setlength{\tabcolsep}{3.8pt}' '\n')


# ------------------------------------------------------------------------------------- verifier, models, extraction
def verificatore():
    rows = []
    for m, nome in MODELS:
        v = X['verifier'][m]
        rows.append(riga(nome, n(v['accepted_total']), n(v['accepted_not_valid']), n(100 * v['precision'], 1),
                         n(v['rejected_but_valid_structure_exports']), n(100 * v['recall_structure_exports'], 1)))
    header = (r' & \multicolumn{3}{c}{Piani accettati dal verificatore} & \multicolumn{2}{c}{Piani validi respinti} \\' '\n'
              r'\cmidrule(lr){2-4}\cmidrule(l){5-6}' '\n'
              r'Modello & Totale & Non validi & Precisione (\%) & Numero & Richiamo (\%) \\')
    scrivi('verificatore', '@{}lrrrrr@{}', header, rows,
           'thesis_extra_20261127.metrics.json, verifier (confronto con il valutatore ufficiale, tutte le configurazioni)')


def qwen_glm():
    rows = []
    for k in ('B0-initial', 'D-chain-initial', 'D-chain-global', 'D-chain-R5'):
        c = X['cross_model'][k]
        rows.append(riga(TP_NAME[k], c['qwen'], c['glm'], c['both'], c['only_qwen'], c['only_glm'], c['neither'],
                         pc(c['both'] + c['neither'], 308)))
    header = (r' & \multicolumn{2}{c}{Validi} & \multicolumn{4}{c}{Richieste} & \\' '\n'
              r'\cmidrule(lr){2-3}\cmidrule(lr){4-7}' '\n'
              r'Configurazione & Qwen & GLM & Entrambi & Solo Qwen & Solo GLM & Nessuno & Accordo \\')
    scrivi('qwen_glm', '@{}lrrrrrrr@{}', header, rows, pre=r'\setlength{\tabcolsep}{3.5pt}' '\n', fonte= 'thesis_extra_20261127.metrics.json, cross_model')


def estrazione():
    rows = []
    for m, nome in MODELS:
        e = X['extraction'][m]
        ok = e['d_chain_r5_pass_when_extraction_correct']
        rows.append(riga(nome, f"{e['all_fields_correct']} su 308", f"{e['terminal_correct']} su 308",
                         f"{e['local_constraints_exact']} su {e['local_constraints_annotated']}",
                         f"{ok['passed']} su {ok['n']} ({pc(ok['passed'], ok['n'])}\\%)"))
    header = (r'Modello & Tutti i campi & Città finale & Vincoli locali & GC + RBC valido \\' '\n'
              r" & corretti & corretta & esatti & se l'estrazione è corretta \\")
    scrivi('estrazione', '@{}lcccc@{}', header, rows,
           'thesis_extra_20261127.metrics.json, extraction (TravelPlanner; su Trip 0 errori su 120)')


def robustezza():
    r = X['robustness']
    rows = [riga(f'TravelPlanner, {nome}', n(r['tp'][m]['calls']), n(r['tp'][m]['retries']),
                 n(r['tp'][m]['calls_without_answer'])) for m, nome in MODELS]
    rows += [riga(f'Trip, {RUN[run]}', n(r['trip'][run]['calls']), n(r['trip'][run]['retries']),
                  n(r['trip'][run]['without_answer'])) for run in RUNS]
    header = r'Campagna & Chiamate & Ritentativi & Senza risposta finale \\'
    scrivi('robustezza', '@{}lrrr@{}', header, rows, 'thesis_extra_20261127.metrics.json, robustness')


def riparazione_classi():
    src = S['repair_by_failure_class']
    items = [('TravelPlanner, Qwen, GC', 'solo errori locali', 'travelplanner/qwen/solo locali / vicinato / aggregati'),
             (f"Trip, {NOMI['A_greedy']}", 'solo errori locali', 'trip/A_greedy/solo locali / vicinato / aggregati'),
             (f"Trip, {NOMI['A_greedy']}", 'vincoli a catena', 'trip/A_greedy/con vincoli a catena'),
             (f"Trip, {NOMI['main']}", 'solo errori locali', 'trip/main/solo locali / vicinato / aggregati')]
    rows = []
    for a, b, key in items:
        s, g = src[key]['selettiva'], src[key]['globale']
        rows.append(riga(a, b, f"{s['saved']} su {s['attempts']}", n(100 * s['rate'], 1),
                         f"{g['saved']} su {g['attempts']}", n(100 * g['rate'], 1)))
    header = (r' & & \multicolumn{2}{c}{Selettiva} & \multicolumn{2}{c}{Globale (RG)} \\' '\n'
              r'\cmidrule(lr){3-4}\cmidrule(l){5-6}' '\n'
              r'Benchmark e costruzione & Errori del piano & Salvati & \% & Salvati & \% \\')
    scrivi('riparazione_classi', '@{}llrrrr@{}', header, rows,
           'structure_full_20261127.metrics.json, repair_by_failure_class (classe dalla spec, prima della riparazione)',
           pre=r'\small' '\n' r'\setlength{\tabcolsep}{4pt}' '\n')



# ---------------------------------------------------------------------------------------------------- checks
def check():
    """Spot checks against the numbers already published in the 27/11 reports."""
    q = S['tp']['qwen']['exports']
    assert (q['B0-initial']['valid'], q['D-chain-initial']['valid'], q['D-chain-R5']['valid']) == (68, 196, 252)
    g = S['tp']['glm']['exports']
    assert (g['B0-initial']['valid'], g['D-chain-initial']['valid'], g['D-chain-R5']['valid']) == (78, 209, 236)
    assert g['D-chain-R2']['valid'] == 237
    for cfg, rate in T['trip_a3_pooled']['rates'].items():
        for arm, r in rate.items():
            key = f'{cfg}/{arm}'
            if key in S['trip']['runs']['v1.3']:
                v = sum(S['trip']['runs'][run][key]['valid'] for run in RUNS)
                assert v == r['valid'], key
                lo, hi = wilson(v, r['n'])
                assert abs(lo - r['wilson95'][0]) < 0.002 and abs(hi - r['wilson95'][1]) < 0.002, key
    assert X['verifier']['qwen']['accepted_not_valid'] == 0 and X['verifier']['glm']['accepted_not_valid'] == 12


def main():
    check()
    tp_risultati()
    tp_risultati_completi()
    tp_metriche_standard()
    tp_blocchi()
    trip_risultati()
    trip_completa()
    trip_test_appaiati()
    trip_blocchi()
    costi()
    riparazione_classi()
    verificatore()
    qwen_glm()
    estrazione()
    robustezza()


if __name__ == '__main__':
    main()
