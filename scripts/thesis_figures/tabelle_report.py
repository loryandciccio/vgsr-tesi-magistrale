"""The thesis tables that until now lived only in the markdown reports, in the style of tabelle_tesi.py.

Numbers come from the saved metrics where they exist (no network, no model call, no evaluator):
    docs/reports/qwen308_official_evaluation_20261120.metrics.json   Final Pass on the 1,000 test queries
    docs/reports/glm308_official_evaluation_20261121.metrics.json
    docs/reports/failure_categories_20261126.metrics.json            where the queries are lost, Trip errors
    docs/reports/repair_locality_20261126.metrics.json               what each selective round does
    docs/reports/structure_full_20261127.metrics.json                spec criterion, valid plans
    docs/reports/thesis_extra_20261127.metrics.json                  outcomes, prompt-cache estimate
and otherwise from dati_report.py, transcribed by hand with the source of each block.
Writes tesi/tabelle/<name>.tex.

    python3 -I -B scripts/thesis_figures/tabelle_report.py
"""
import json
import sys
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dati_report as D  # noqa: E402
import tabelle_tesi as T  # noqa: E402
from stile import nome_tp, nome_trip, RUN  # noqa: E402
from tabelle_tesi import gruppo, n, pc, pval, riga  # noqa: E402

REP = T.REP
scrivi = partial(T.scrivi, script='tabelle_report.py')
Q_OFF = json.loads((REP / 'qwen308_official_evaluation_20261120.metrics.json').read_text())
G_OFF = json.loads((REP / 'glm308_official_evaluation_20261121.metrics.json').read_text())
FAIL = json.loads((REP / 'failure_categories_20261126.metrics.json').read_text())
LOC = json.loads((REP / 'repair_locality_20261126.metrics.json').read_text())
S, X = T.S, T.X
RUNS = (('v1.3', 'Run principale'), ('v1.4', 'Replica'))


def frac(k, tot):
    return f'{k} su {tot}'


def conto(k, tot):
    """'345 (61\\%)' with the share in percent."""
    return f'{n(k)} ({pc(k, tot)}\\%)'


def vs(w, l):
    return f'{w}--{l}'


def testo(colspec, header, rows, nome, fonte, size=r'\small', stretch='1.15'):
    """Tables of short sentences: smaller font and ragged-right paragraph columns."""
    pre = size + '\n' + rf'\renewcommand{{\arraystretch}}{{{stretch}}}' + '\n'
    scrivi(nome, colspec, header, rows, fonte, pre=pre)


RAG = r'>{\raggedright\arraybackslash}'


# --------------------------------------------------------------------------------------- TravelPlanner, held-out
def tp_validation():
    rows = []
    for g, (titolo, righe) in enumerate(D.VALIDATION):
        rows.append(gruppo(titolo, 6))
        for name, delivered, csmicro, csmacro, hardmacro, valid in righe:
            rows.append(riga(name, delivered, n(csmicro, 3), csmacro, hardmacro, rf'\textbf{{{valid}}}'
                             if valid == 26 else valid))
        if g < len(D.VALIDATION) - 1:
            rows.append(r'\addlinespace')
    header = (r' & & \multicolumn{2}{c}{\emph{Commonsense}} & \multicolumn{1}{c}{\emph{Hard}} & \\' '\n'
              r'\cmidrule(lr){3-4}\cmidrule(lr){5-5}' '\n'
              r'Configurazione & Consegnati & micro & macro & macro & Validi \\')
    scrivi('tp_validation', '@{}lrrrrr@{}', header, rows,
           'dati_report.VALIDATION (cohort_v4_3_validation_live_20261110.md, cohort_v4_3_ablation_live_20261111.md)')


def tp_test_preregistrati():
    rows = []
    for g, (titolo, righe) in enumerate(D.TEST_PREREGISTRATI):
        rows.append(gruppo(titolo, 5))
        for name, ruolo, w, l, p, holm in righe:
            rows.append(riga(name, ruolo, vs(w, l), pval(p), '---' if holm is None else pval(holm)))
        if g < len(D.TEST_PREREGISTRATI) - 1:
            rows.append(r'\addlinespace')
    header = r'Confronto & Ipotesi & Vince--perde & $p$ & $p$ di Holm \\'
    scrivi('tp_test_preregistrati', '@{}llrrr@{}', header, rows,
           'dati_report.TEST_PREREGISTRATI (validation, ablazione, riparazione su validation)', pre=r'\small' '\n')


def tp_ablazione_regole():
    rows = [riga(name, *['---' if c is None else f'{c[0]} su {c[1]}' for c in cells])
            for name, cells in D.ABLAZIONE_REGOLE]
    header = 'Regola violata & ' + ' & '.join(D.ABLAZIONE_COLONNE) + r' \\'
    scrivi('tp_ablazione_regole', '@{}lrrrr@{}', header, rows,
           'dati_report.ABLAZIONE_REGOLE (cohort_v4_3_ablation_live_20261111.md)')


def tp_riparazione_validation():
    rows = []
    for name, vals in D.RIPARAZIONE_VALIDATION:
        best = max(vals) if name.startswith(('Piani', 'Salvati')) else None
        cells = [rf'\textbf{{{n(v)}}}' if v == best else n(v) for v in vals]
        rows.append(riga(name, *cells))
        if name.startswith(r'\quad partendo da GM'):
            rows.append(r'\addlinespace')
        if name == 'Salvati entro 12 chiamate':
            rows.append(r'\addlinespace')
    header = ' & ' + ' & '.join(D.RIPARAZIONE_VALIDATION_COLONNE) + r' \\'
    scrivi('tp_riparazione_validation', '@{}lrrrr@{}', header, rows,
           'dati_report.RIPARAZIONE_VALIDATION (phase_b_validation_test_live_20261112.md)')


def tp_pilot_riparazione():
    rows = []
    for name, stati, valid, calls, within in D.PILOTI:
        rows.append(riga(name, stati, *[n(v) for v in valid], *[n(c) for c in calls], *[n(w) for w in within]))
    header = (r' & & \multicolumn{3}{c}{Validi} & \multicolumn{3}{c}{Chiamate} & \multicolumn{3}{c}{Entro 4} \\'
              '\n' r'\cmidrule(lr){3-5}\cmidrule(lr){6-8}\cmidrule(l){9-11}' '\n'
              r'Cosa cambia & Piani & RS & RB & RBC & RS & RB & RBC & RS & RB & RBC \\')
    scrivi('tp_pilot_riparazione', f'@{{}}{RAG}p{{3.5cm}}rrrrrrrrrr@{{}}', header, rows,
           'dati_report.PILOTI (decisions.md, 11/11, 15/11, 16/11)', pre='\\setlength{\\tabcolsep}{4pt}\n')


# ----------------------------------------------------------------------------------------- TravelPlanner, test
def tp_final_pass():
    """Leaderboard metrics on the 1,000 test queries: the 692 queries not run count as failed."""
    keys = ['B0-initial'] + T.TP_BUILD + T.TP_REPAIR
    q = {k: Q_OFF['exports'][k]['official_full_test'] for k in keys}
    g = {k: G_OFF['summary'][k]['official_full_test_final_pass_rate'] for k in keys}
    cols = ('Delivery Rate', 'Commonsense Constraint Micro Pass Rate', 'Commonsense Constraint Macro Pass Rate',
            'Hard Constraint Micro Pass Rate', 'Hard Constraint Macro Pass Rate', 'Final Pass Rate')
    best_q = max(v['Final Pass Rate'] for v in q.values())
    best_g = max(g.values())

    def cells(k):
        c = [n(100 * q[k][col], 1) for col in cols] + [n(100 * g[k], 1)]
        if q[k]['Final Pass Rate'] == best_q:
            c[5] = rf'\textbf{{{c[5]}}}'
        if g[k] == best_g:
            c[6] = rf'\textbf{{{c[6]}}}'
        return c
    rows = [riga(nome_tp('B0-initial'), *cells('B0-initial')), gruppo('Solo costruzione', 8)]
    rows += [riga(nome_tp(k), *cells(k)) for k in T.TP_BUILD]
    rows += [gruppo('Costruzione e riparazione', 8)] + [riga(nome_tp(k), *cells(k)) for k in T.TP_REPAIR]
    header = (r' & \multicolumn{6}{c}{Qwen} & GLM \\' '\n'
              r'\cmidrule(lr){2-7}\cmidrule(l){8-8}' '\n'
              r' & & \multicolumn{2}{c}{\emph{Commonsense}} & \multicolumn{2}{c}{\emph{Hard}} & & \\' '\n'
              r'\cmidrule(lr){3-4}\cmidrule(lr){5-6}' '\n'
              r'Configurazione & \emph{Delivery} & micro & macro & micro & macro & \emph{Final Pass} & \emph{Final Pass} \\')
    scrivi('tp_final_pass', '@{}lrrrrrrr@{}', header, rows,
           'qwen308_official_evaluation_20261120.metrics.json exports.*.official_full_test; '
           'glm308_official_evaluation_20261121.metrics.json summary.*.official_full_test_final_pass_rate',
           pre='\\setlength{\\tabcolsep}{4.5pt}\n')


def tp_dove_si_perde():
    """Where each of the 308 queries ends with GC + RBC, both models."""
    o = {m: X['outcomes'][m] for m in ('qwen', 'glm')}
    e = {m: o[m]['exports']['D-chain-R5'] for m in o}
    s0 = {m: S['tp'][m]['exports']['D-chain-initial']['valid'] for m in o}
    nd = {m: o[m]['not_delivered_causes_D_chain'] for m in o}
    for m in o:
        assert s0[m] + (e[m]['valid'] - s0[m]) + e[m]['delivered_failed'] + e[m]['not_delivered'] == 308
        assert sum(nd[m].values()) == e[m]['not_delivered']
        assert sum(e[m]['failed_checks'].values()) == e[m]['delivered_failed']

    def two(f):
        return [n(f(m)) for m in ('qwen', 'glm')]
    rows = [
        riga('Validi senza riparazione', *two(lambda m: s0[m])),
        riga('Salvati da RBC', *two(lambda m: e[m]['valid'] - s0[m])),
        riga(r'\textbf{Validi}', *[rf'\textbf{{{c}}}' for c in two(lambda m: e[m]['valid'])]),
        r'\addlinespace',
        riga('Consegnati, ma non validi', *two(lambda m: e[m]['delivered_failed'])),
        riga(r'\quad budget superato', *two(lambda m: e[m]['failed_checks'].get('valid_cost', 0))),
        riga(r'\quad cucina richiesta assente', *two(lambda m: e[m]['failed_checks'].get('valid_cuisine', 0))),
        r'\addlinespace',
        riga('Non consegnati', *two(lambda m: e[m]['not_delivered'])),
        riga(r'\quad ritorno alla partenza letto come sola andata', *two(lambda m: nd[m].get('terminal_conflict', 0))),
        riga(r'\quad richiesta letta in modo incompleto', *two(lambda m: nd[m].get('interpretation_incomplete', 0))),
        riga(r'\quad risposta del modello non valida', *two(lambda m: nd[m].get('invalid_output', 0))),
        riga(r'\quad segmenti del viaggio non utilizzabili', *two(lambda m: nd[m].get('segments_not_usable', 0))),
        r'\midrule',
        riga('Totale', '308', '308'),
    ]
    scrivi('tp_dove_si_perde', '@{}lrr@{}', r'Esito con GC + RBC & Qwen & GLM \\', rows,
           'thesis_extra_20261127.metrics.json outcomes.<modello>; structure_full_20261127.metrics.json tp.<modello>.exports')


# ------------------------------------------------------------------------------------------------------- Trip
FAM = {'city_set': 'lista', 'direct_flight': 'volo', 'event_window': 'evento'}
TRIP_CFG = (('main/direct', 'main/direct/S0'), ('main/guards', 'main/guards/S0'), ('A_greedy/guards', 'A_greedy/guards/S0'))


def trip_vincoli_violati():
    rows = []
    for i, (run, titolo) in enumerate(RUNS):
        rows.append(gruppo(f'{titolo}, 60 record', 11))
        for key, cfg in TRIP_CFG:
            d = FAIL['trip'][run][key]
            assert d['extraction_failed'] == 0
            pre, post = d['s0_fail_families'], d['after_global_fail_families']
            altri = lambda f: sum(v for k, v in f.items() if k not in FAM)  # noqa: E731
            rows.append(riga(nome_trip(cfg), d['s0_valid'], *[pre.get(k, 0) for k in FAM], altri(pre),
                             d['after_global_valid'], *[post.get(k, 0) for k in FAM], altri(post)))
        if i == 0:
            rows.append(r'\addlinespace')
    sub = 'Validi & Lista & Volo & Evento & Altri'
    header = (r' & \multicolumn{5}{c}{Primo piano} & \multicolumn{5}{c}{Dopo RG} \\' '\n'
              r'\cmidrule(lr){2-6}\cmidrule(l){7-11}' '\n'
              rf'Configurazione & {sub} & {sub} \\')
    scrivi('trip_vincoli_violati', '@{}lrrrrrrrrrr@{}', header, rows,
           'failure_categories_20261126.metrics.json trip.<run>.<configurazione>', pre='\\small\n\\setlength{\\tabcolsep}{3pt}\n')


def trip_lunghezza():
    sizes = ('3-5', '6-7', '8+')
    rows = []
    for run, titolo in RUNS:
        for key, cfg in TRIP_CFG[:2]:
            d = FAIL['trip'][run][key]
            assert sum(d['s0_fail_by_size'].values()) == d['episodes'] - d['s0_valid']
            cells = []
            for s in sizes:
                k, tot = d['s0_fail_by_size'].get(s, 0), d['size'][s]
                cells.append(f'{k} su {tot} ({pc(k, tot)}\\%)')
            rows.append(riga(f'{titolo}, {nome_trip(cfg)}', *cells))
    header = r'Run e configurazione & 3--5 città & 6--7 città & 8 o più città \\'
    scrivi('trip_lunghezza', '@{}lrrr@{}', header, rows,
           'failure_categories_20261126.metrics.json trip.<run>.<configurazione>.s0_fail_by_size',
           pre=r'\small' '\n' r'\setlength{\tabcolsep}{4pt}' '\n')


# ----------------------------------------------------------------------------------------- repair, comparison
def riparazione_round():
    tp = LOC['tp_selective_rounds']
    agg = {k: sum(v.get(k, 0) for v in tp.values()) for k in ('rounds', 'accepted', 'fails_down', 'fails_same', 'fails_up')}
    trip = LOC['trip_selective_rounds']
    for d in [agg] + list(trip.values()):
        assert d['fails_down'] + d['fails_same'] + d['fails_up'] == d['rounds']

    def cells(d):
        return [n(d['rounds'])] + [conto(d[k], d['rounds']) for k in ('accepted', 'fails_down', 'fails_same', 'fails_up')]
    rows = [riga('TravelPlanner, RB e RBC', *cells(agg)),
            riga('Trip, RB', *cells(trip['R4-P0'])),
            riga('Trip, RBC', *cells(trip['R5-P1']))]
    header = (r' & & & \multicolumn{3}{c}{Errori del piano} \\' '\n' r'\cmidrule(l){4-6}' '\n'
              r'Benchmark e riparazione & Tentativi & Accettati & in calo & invariati & in aumento \\')
    scrivi('riparazione_round', '@{}lrrrrr@{}', header, rows,
           'repair_locality_20261126.metrics.json tp_selective_rounds, trip_selective_rounds',
           pre='\\setlength{\\tabcolsep}{4pt}\n')


def riparazione_dove_cambia():
    w = LOC['trip_successful_repairs_where']
    rows = []
    for code, name in (('global', 'RG'), ('R4-P0', 'RB'), ('R5-P1', 'RBC')):
        d = w[f'structured/{code}']
        prima, dopo = d.get('changes_before_first_fail', 0), d.get('changes_at_or_after', 0)
        rows.append(riga(name, prima, dopo, prima + dopo))
    header = r'Riparazione & Prima della tappa fallita & Dalla tappa fallita in poi & Riparazioni riuscite \\'
    scrivi('riparazione_dove_cambia', '@{}lrrr@{}', header, rows,
           'repair_locality_20261126.metrics.json trip_successful_repairs_where.structured/*')


NOMI_VINCOLI = {
    'city_set': 'città nella lista ammessa', 'direct_flight': 'volo diretto fra tappe consecutive',
    'distinct_cities': 'città tutte diverse', 'event_window': "evento dentro la finestra di date",
    'total_days': 'durata totale del viaggio',
}


def criterio_spec():
    sp = S['spec_dependencies']
    trip, tp = sp['trip']['n=8'], sp['travelplanner']['n=3']
    rows = [gruppo('Trip, viaggio di 8 tappe', 4)]
    for k in ('city_set', 'direct_flight', 'distinct_cities', 'event_window', 'total_days'):
        c = trip[k]
        name = NOMI_VINCOLI[k][0].upper() + NOMI_VINCOLI[k][1:]
        if c['cls'] == 'a catena':
            name, cls = rf'\textbf{{{name}}}', rf'\textbf{{{c["cls"]}}}'
        else:
            cls = c['cls']
        rows.append(riga(name, cls, c['max_positions'], c['max_derivation_depth']))
    rows += [r'\addlinespace', gruppo('TravelPlanner, viaggio di 3 giorni', 4)]
    classes = {}
    for k, c in tp.items():
        if not k.startswith('_'):
            classes.setdefault(c['cls'], []).append(c)
    assert {k: len(v) for k, v in classes.items()} == sp['travelplanner']['class_counts']
    assert all(c['max_derivation_depth'] == 0 for v in classes.values() for c in v)
    rows.append(riga(f'trasporto, pasti, attività, alloggio, presenze ({len(classes["locale"])} vincoli)', 'locale',
                     max(c['max_positions'] for c in classes['locale']), 0))
    rows.append(riga('budget, ristoranti e attrazioni diversi, soggiorno minimo, mezzi di trasporto '
                     f'({len(classes["aggregato"])} vincoli)', 'aggregato', 'tutte', 0))
    rows += [r'\midrule',
             riga(r'\multicolumn{3}{@{}l}{Posizioni raggiunte da una decisione attraverso valori calcolati}',
                  ''),
             riga(r'\quad Trip', '', '', f'{pc(sp["trip"]["n=8"]["_coupling"]["mean_share_through_derived_chain"], 1)}\\%'),
             riga(r'\quad TravelPlanner', '', '',
                  f'{pc(sp["travelplanner"]["n=3"]["_coupling"]["mean_share_through_derived_chain"], 1)}\\%')]
    header = r'Vincolo & Classe & Posizioni lette & Passaggi di calcolo \\'
    scrivi('criterio_spec', f'@{{}}{RAG}p{{6.1cm}}lrr@{{}}', header, rows,
           'structure_full_20261127.metrics.json spec_dependencies (n=8 per Trip, n=3 per TravelPlanner)')


def cache_stima():
    c = X['cache_qwen']
    per = c['per_query']
    q = c['queries']
    rows = [gruppo('Per configurazione', 4)]
    for key, name in (('B0', 'LLM da solo'), ('D-chain', 'GC'), ('D-chain + R5', 'GC + RBC'), ('D-chain + globale', 'GC + RG')):
        d = per[key]
        rows.append(riga(name, n(d['input_per_query']), f'{pc(d["cacheable"], 1)}\\%', n(d['uncached_per_query'])))
    rows += [r'\addlinespace', gruppo('Per fase, con GC', 4)]
    for key, name in (('shared prefix', 'lettura della richiesta'), ('D-chain construction', 'costruzione'),
                      ('D-chain repair R5', 'riparazione RBC'), ('D-chain repair global', 'riparazione RG')):
        d = c[key]
        rows.append(riga(name, n(d['input_tokens'] / q), f'{pc(d["cacheable_with_system_reuse"], 1)}\\%',
                         n(d['uncached_input_tokens'] / q)))
    # the phases add up to the configurations
    assert abs((c['shared prefix']['input_tokens'] + c['D-chain construction']['input_tokens']) / q
               - per['D-chain']['input_per_query']) < 1
    header = r' & Token di input & Ripetibili & Non ripetibili \\'
    scrivi('cache_stima', '@{}lrrr@{}', header, rows,
           'thesis_extra_20261127.metrics.json cache_qwen (media sulle 308 richieste, Qwen)')


# --------------------------------------------------------------------------------------- sentences in tables
def ipotesi(nome, dati, fonte):
    rows = [riga(i + 1, h, e, d) for i, (h, e, d) in enumerate(dati)]
    rows.insert(2, r'\addlinespace')
    header = r'& Ipotesi & Esito & Dati \\'
    testo(f'@{{}}r{RAG}p{{5.0cm}}{RAG}p{{2.3cm}}{RAG}p{{5.8cm}}@{{}}', header, rows, nome, fonte)


def guida_blocchi():
    rows = [riga(*r) for r in D.GUIDA]
    header = r'Proprietà del problema & Blocco consigliato & Evidenza \\'
    testo(f'@{{}}{RAG}p{{4.0cm}}{RAG}p{{4.9cm}}{RAG}p{{4.9cm}}@{{}}', header, rows, 'guida_blocchi',
          'dati_report.GUIDA (tesi_risultati_completi_20261127.md, sezione 9)')


def storia(nome, dati, fonte):
    rows = [riga(*r) for r in dati]
    header = r'Problema & Cosa cambia & Effetto \\'
    # 19 rows: plain line spacing keeps the table within one page.
    testo(f'@{{}}{RAG}p{{3.5cm}}{RAG}p{{5.5cm}}{RAG}p{{4.9cm}}@{{}}', header, rows, nome, fonte, size=r'\footnotesize',
          stretch='1.0')


# ------------------------------------------------------------------------------------------ descriptive tables
def statuto_evidenze():
    rows = [riga(*r) for r in D.STATUTO]
    header = r'Evidenza & Dati & Statuto & Domande \\'
    testo(f'@{{}}{RAG}p{{3.5cm}}{RAG}p{{3.9cm}}{RAG}p{{4.5cm}}{RAG}p{{1.7cm}}@{{}}', header, rows, 'statuto_evidenze',
          'dati_report.STATUTO')


def impostazioni_esperimenti():
    rows = []
    for g, (titolo, righe) in enumerate(D.IMPOSTAZIONI):
        rows.append(gruppo(titolo, 3))
        rows += [riga(*r) for r in righe]
        if g < len(D.IMPOSTAZIONI) - 1:
            rows.append(r'\addlinespace')
    testo(f'@{{}}{RAG}p{{4.3cm}}{RAG}p{{5.3cm}}{RAG}p{{4.2cm}}@{{}}', r' & TravelPlanner & Trip \\', rows,
          'impostazioni_esperimenti', 'dati_report.IMPOSTAZIONI (limiti di token dichiarati dal servizio, non verificati)')


def minacce_validita():
    rows = [riga(*r) for r in D.MINACCE]
    testo(f'@{{}}{RAG}p{{5.4cm}}{RAG}p{{3.0cm}}{RAG}p{{5.4cm}}@{{}}', r'Limite & Dove pesa & Come è trattato \\', rows,
          'minacce_validita', 'dati_report.MINACCE')


def caratteristiche_benchmark():
    rows = [riga(*r) for r in D.BENCHMARK]
    testo(f'@{{}}{RAG}p{{3.4cm}}{RAG}p{{5.2cm}}{RAG}p{{5.2cm}}@{{}}', r' & TravelPlanner & Trip \\', rows,
          'caratteristiche_benchmark', 'dati_report.BENCHMARK')


def affidabilita_verifica():
    rows = [riga(*r) for r in D.VERIFICA]
    testo(f'@{{}}{RAG}p{{9.0cm}}{RAG}p{{4.8cm}}@{{}}', r'Controllo & Esito \\', rows, 'affidabilita_verifica',
          'dati_report.VERIFICA')

def posizionamento():
    rows = [riga(*r) for r in D.POSIZIONAMENTO]
    rows.insert(-1, r'\midrule')
    testo(f'@{{}}{RAG}p{{3.5cm}}{RAG}p{{3.1cm}}{RAG}p{{3.4cm}}{RAG}p{{3.5cm}}@{{}}',
          r'Approccio & Chi costruisce il piano & Chi lo verifica & Dopo un errore \\', rows, 'posizionamento',
          'dati_report.POSIZIONAMENTO (abstract letti il 29/11/2026, vedi bibliografia.bib)')


# ---------------------------------------------------------------------------------------------------- checks
def check():
    q, g = Q_OFF['exports'], G_OFF['summary']
    assert q['D-chain-R5']['official_full_test']['Final Pass Rate'] == 0.252
    assert q['B0-initial']['official_full_test']['Final Pass Rate'] == 0.068
    for k in ['B0-initial'] + T.TP_BUILD + T.TP_REPAIR:
        # the 1,000-query rate is the 308-query count over 1,000
        assert round(1000 * q[k]['official_full_test']['Final Pass Rate']) == S['tp']['qwen']['exports'][k]['valid'], k
        assert round(1000 * g[k]['official_full_test_final_pass_rate']) == S['tp']['glm']['exports'][k]['valid'], k
    f = FAIL['travelplanner']['d_chain_r5_funnel']
    assert (f['valid_at_S0'], f['repaired_by_R5'], f['not_delivered'], f['R5_not_repaired']) == (196, 56, 41, 15)
    assert LOC['pooled']['TravelPlanner/all']['selective_valid'] == 214
    # transcribed numbers that also appear in the metrics
    assert D.TEST_PREREGISTRATI[2][1][0][2:4] == (7, 0)
    assert [r[5] for r in D.VALIDATION[0][1]] == [0, 25, 26]


def main():
    check()
    tp_validation()
    tp_test_preregistrati()
    tp_ablazione_regole()
    tp_riparazione_validation()
    tp_pilot_riparazione()
    tp_final_pass()
    tp_dove_si_perde()
    trip_vincoli_violati()
    trip_lunghezza()
    riparazione_round()
    riparazione_dove_cambia()
    criterio_spec()
    cache_stima()
    ipotesi('trip_ipotesi_principale', D.IPOTESI_PRINCIPALE,
            f'dati_report.IPOTESI_PRINCIPALE ({RUN["v1.3"]}: ipotesi e verifica nei report della run)')
    ipotesi('trip_ipotesi_replica', D.IPOTESI_REPLICA,
            f'dati_report.IPOTESI_REPLICA ({RUN["v1.4"]}: ipotesi e verifica nei report della run)')
    guida_blocchi()
    storia('storia_travelplanner', D.STORIA_TRAVELPLANNER, 'dati_report.STORIA_TRAVELPLANNER (mappa_tesi.md, sezione 1)')
    storia('storia_trip', D.STORIA_TRIP, 'dati_report.STORIA_TRIP (mappa_tesi.md, sezione 1)')
    statuto_evidenze()
    impostazioni_esperimenti()
    minacce_validita()
    caratteristiche_benchmark()
    affidabilita_verifica()
    posizionamento()


if __name__ == '__main__':
    main()
