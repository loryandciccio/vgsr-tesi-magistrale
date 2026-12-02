"""Offline analysis of the NATURAL PLAN Trip v1.4 live run (no network, no model call).

Copy of analyze_np_trip_live_v1_3.py adapted to v1.4: benchmark natural_plan_trip_live_v1_4 (60 new
test records), the same variants, conditions, arms and paired comparisons of ``metrics.paired``,
plus the secondary metrics of the v1.4 protocol: from the R4-P0 / R5-P1 traces, unchanged trials,
swaps applied and skipped by reason, suffix escalations and their start, stop statuses and repair
calls per episode; and a side-by-side table with the saved v1.3 run computed by the same code.
The v1.3 records are different: the side-by-side is a comparison between samples, not paired,
without a statistical test. Reads only ``out/`` of the two runs and their test splits; writes JSON
to stdout. The official exact match is computed after the run on the exports, never used as
repair feedback.

    python3 -I -B experiments/analyze_np_trip_live_v1_4.py [../results/kernel_v1_live_np_trip_v1_4 [../results/kernel_v1_live_np_trip_v1_3]]

Delivered success (primary): kernel_pass of the final state AND export_roundtrip.ok (``delivered``).
Paired tests: exact two-sided sign test on the discordant episodes.
"""
from collections import Counter, defaultdict
from math import comb
import json
from pathlib import Path
import sys

GEN = Path(__file__).resolve().parents[1]
WT = GEN.parent
sys.path.insert(0, str(GEN))
sys.path.insert(0, str(GEN / 'experiments'))
sys.path.insert(0, str(GEN / 'parity'))

from formats.natural_plan import evaluator_view  # noqa: E402
from natural_plan_trip_live_split import exact_match  # noqa: E402
from natural_plan_check import official_score  # noqa: E402

def analyze(R, BENCH, test_path):
    OUT = R / 'out'
    camp = json.loads((OUT / 'campaigns.json').read_text())
    certs = json.loads((OUT / 'certificates.json').read_text())
    report = json.loads((OUT / 'report.json').read_text())
    test = json.loads(Path(test_path).read_text())
    res = dict(report=report)
    episodes = {}
    for key, c in camp.items():
        v = key.split('/')[0]
        for e in c['episodes']:
            episodes[(v, e['id'])] = e
    res['summaries'] = {key.split('/')[0]: c.get('summary') for key, c in sorted(camp.items())}


    def sign_test(b, c):
        """Exact two-sided sign test: b = only first succeeds, c = only second succeeds."""
        n = b + c
        if n == 0:
            return 1.0
        k = min(b, c)
        p = 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n
        return min(1.0, p)


    def text_of(row):
        e = episodes.get((row['variant'], row['episode']))
        cond = ((e or {}).get('conditions') or {}).get(row['condition']) or {}
        if row['source'] == 'repair':
            return ((cond.get('repair') or {}).get(row['arm']) or {}).get('export')
        if row['source'] == 'initial':
            return (cond.get('construction') or {}).get('export')
        return None


    # per variant x condition x arm
    tab = defaultdict(Counter)
    cell = {}
    for row in certs:
        v, cnd, a, ep = row['variant'], row['condition'], row['arm'], row['episode']
        t = tab[(v, cnd, a)]
        t['n'] += 1
        ds = bool(row['kernel_pass']) and row['delivered'] is True
        t['delivered_success'] += ds
        t['success_field'] += bool(row['success'])
        t['kernel_pass'] += bool(row['kernel_pass'])
        t['certified'] += bool(row['certified'])
        t['delivered_true'] += row['delivered'] is True
        t['delivered_false'] += row['delivered'] is False
        t['src:' + str(row['source'])] += 1
        t['state:' + str(row['state'])] += 1
        t['calls'] += row['calls'] or 0
        e = episodes.get((v, ep)) or {}
        cond = (e.get('conditions') or {}).get(cnd) or {}
        rep = (cond.get('repair') or {}).get(a) or {}
        if rep.get('status'):
            t['status:' + rep['status']] += 1
        constr_ok = bool(((cond.get('construction') or {}).get('kernel') or {}).get('kernel_pass'))
        if row['kernel_pass']:
            t['pass_from_construction' if constr_ok else 'pass_rescued_by_repair'] += 1
        text = text_of(row)
        rec = test[ep]
        em = bool(text) and exact_match(rec, text)
        em2 = bool(text) and official_score(rec['cities'], rec['durations'], evaluator_view(text)) == 1
        assert em == em2, (v, cnd, a, ep)
        t['exact_match'] += em
        t['kernel_pass_not_em'] += bool(row['kernel_pass']) and not em
        t['em_not_kernel_pass'] += em and not row['kernel_pass']
        cell[(v, cnd, a, ep)] = dict(ds=ds, em=em, kp=bool(row['kernel_pass']), nc=rec['num_cities'])
    res['arms'] = {f'{v}/{c}/{a}': dict(t) for (v, c, a), t in sorted(tab.items())}

    # S0 (construction) per variant x condition
    s0 = defaultdict(Counter)
    s0cell = {}
    for (v, ep), e in episodes.items():
        for cnd, cond in (e.get('conditions') or {}).items():
            con = cond.get('construction') or {}
            kp = bool((con.get('kernel') or {}).get('kernel_pass'))
            ok = bool((con.get('export_roundtrip') or {}).get('ok'))
            text = con.get('export')
            rec = test[ep]
            em = bool(text) and exact_match(rec, text)
            t = s0[(v, cnd)]
            t['n'] += 1
            t['delivered_success'] += kp and ok
            t['kernel_pass'] += kp
            t['exact_match'] += em
            t['calls'] += (con.get('cost') or {}).get('calls', 0)
            t['node_errors'] += len(con.get('node_errors') or [])
            so = (con.get('search') or {}).get('outcome')
            if so:
                t['search:' + so] += 1
            s0cell[(v, cnd, ep)] = dict(ds=kp and ok, em=em)
        t = s0[(v, 'extraction')]
        t['failed'] += bool(e.get('extraction_failed'))
    res['s0'] = {f'{v}/{c}': dict(t) for (v, c), t in sorted(s0.items())}


    def paired(xs, ys, key):
        common = sorted(set(xs) & set(ys))
        a = sum(xs[i][key] and ys[i][key] for i in common)
        b = sum(xs[i][key] and not ys[i][key] for i in common)
        c = sum(ys[i][key] and not xs[i][key] for i in common)
        d = len(common) - a - b - c
        return dict(n=len(common), both=a, only_first=b, only_second=c, neither=d, p_sign=sign_test(b, c))


    pairs = {}
    ARMS = ['global', 'R4-P0', 'R5-P1']
    b0 = {ep: s0cell[('main', 'direct', ep)] for (v, c, ep) in s0cell if v == 'main' and c == 'direct'}
    for key in ('ds', 'em'):
        for cnd in ('guards', 'chain'):
            other = {ep: s0cell[('main', cnd, ep)] for (v, c, ep) in s0cell if v == 'main' and c == cnd}
            pairs[f'{key}: B0(main/direct S0) vs main/{cnd} S0'] = paired(b0, other, key)
            for a in ARMS:
                fin = {ep: cell[('main', cnd, a, ep)] for (v, c, aa, ep) in cell if v == 'main' and c == cnd and aa == a}
                pairs[f'{key}: B0(main/direct S0) vs main/{cnd}/{a} final'] = paired(b0, fin, key)
        for v in ('main', 'A_greedy', 'S_search'):
            g = {ep: s0cell[(v, 'guards', ep)] for (vv, c, ep) in s0cell if vv == v and c == 'guards'}
            ch = {ep: s0cell[(v, 'chain', ep)] for (vv, c, ep) in s0cell if vv == v and c == 'chain'}
            pairs[f'{key}: {v} chain S0 vs guards S0'] = paired(ch, g, key)
            for a in ARMS:
                g = {ep: cell[(v, 'guards', a, ep)] for (vv, c, aa, ep) in cell if vv == v and c == 'guards' and aa == a}
                ch = {ep: cell[(v, 'chain', a, ep)] for (vv, c, aa, ep) in cell if vv == v and c == 'chain' and aa == a}
                pairs[f'{key}: {v}/{a} chain vs guards'] = paired(ch, g, key)
    # v1.4 hypotheses H2 and H6: main against A_greedy per arm, Global against R4/R5 per cell
    for key in ('ds',):
        for cnd in ('guards', 'chain'):
            for a in ARMS:
                m = {ep: cell[('main', cnd, a, ep)] for (v, c, aa, ep) in cell if v == 'main' and c == cnd and aa == a}
                g = {ep: cell[('A_greedy', cnd, a, ep)] for (v, c, aa, ep) in cell
                     if v == 'A_greedy' and c == cnd and aa == a}
                pairs[f'{key}: main/{cnd}/{a} vs A_greedy/{cnd}/{a}'] = paired(m, g, key)
            for v in ('main', 'A_greedy'):
                gl = {ep: cell[(v, cnd, 'global', ep)] for (vv, c, aa, ep) in cell
                      if vv == v and c == cnd and aa == 'global'}
                for a in ('R4-P0', 'R5-P1'):
                    o = {ep: cell[(v, cnd, a, ep)] for (vv, c, aa, ep) in cell if vv == v and c == cnd and aa == a}
                    pairs[f'{key}: {v}/{cnd} global vs {a}'] = paired(gl, o, key)
    res['paired'] = pairs

    # by number of cities (delivered success / exact match)
    bync = defaultdict(Counter)
    for (v, cnd, a, ep), x in cell.items():
        k = f'{v}/{cnd}/{a}/{x["nc"]}'
        bync[k]['n'] += 1
        bync[k]['delivered_success'] += x['ds']
        bync[k]['exact_match'] += x['em']
    res['by_num_cities'] = {k: dict(v) for k, v in sorted(bync.items())}
    res['num_cities'] = dict(Counter(r['num_cities'] for r in test.values()))

    # failed / not delivered episodes with reasons (final state)
    fails = []
    for row in certs:
        if row['source'] == 'not_attempted':
            continue
        ds = bool(row['kernel_pass']) and row['delivered'] is True
        if ds:
            continue
        e = episodes.get((row['variant'], row['episode'])) or {}
        cond = (e.get('conditions') or {}).get(row['condition']) or {}
        rep = (cond.get('repair') or {}).get(row['arm']) or {}
        src = rep if row['source'] == 'repair' and 'kernel' in rep else (cond.get('construction') or {})
        k = src.get('kernel') or {}
        fails.append(dict(variant=row['variant'], condition=row['condition'], arm=row['arm'], episode=row['episode'],
                          state=row['state'], source=row['source'], status=rep.get('status'), delivered=row['delivered'],
                          fails=k.get('fails'), unknown=k.get('unknown'), blocking=row['blocking'],
                          roundtrip=(src.get('export_roundtrip') or {}).get('differing')))
    res['not_successful'] = fails
    res['traces'] = traces(camp, test)
    return res


ARMS_SEL = ('R4-P0', 'R5-P1')


def traces(camp, test):
    """Secondary metrics of the v1.4 protocol from the R4/R5 traces, per variant/condition/arm.

    Trials are trace rows with an ``accepted`` field; ``to_repair`` counts only episodes whose S0
    failed (the population of the unchanged-trial hypothesis)."""
    out = {}
    for key, c in sorted(camp.items()):
        v = key.split('/')[0]
        for e in c['episodes']:
            nc = int(test[e['id']]['num_cities'])
            for cnd, cond in (e.get('conditions') or {}).items():
                s0 = bool(((cond.get('construction') or {}).get('kernel') or {}).get('kernel_pass'))
                for a, rep in (cond.get('repair') or {}).items():
                    if a not in ARMS_SEL:
                        continue
                    t = out.setdefault(f'{v}/{cnd}/{a}', Counter())
                    t['episodes'] += 1
                    t['status:' + str(rep.get('status'))] += 1
                    t['calls'] += (rep.get('cost') or {}).get('calls', 0)
                    if s0:
                        continue
                    t['to_repair'] += 1
                    t['calls_to_repair'] += (rep.get('cost') or {}).get('calls', 0)
                    t['to_repair_status:' + str(rep.get('status'))] += 1
                    esc_ep = False
                    for row in rep.get('trace') or []:
                        if 'accepted' not in row:
                            continue
                        t['trials'] += 1
                        t['unchanged'] += bool(row.get('unchanged'))
                        t['accepted'] += bool(row.get('accepted'))
                        for sw in row.get('swaps') or ():
                            t['swap_applied' if sw.get('applied') else 'swap_skipped:' + str(sw.get('reason'))] += 1
                        t['trials_with_applied_swap'] += any(sw.get('applied') for sw in row.get('swaps') or ())
                        if row.get('escalated'):
                            esc_ep = True
                            t['escalations'] += 1
                            t['escalation_accepted'] += bool(row.get('accepted'))
                            note = str(row.get('escalation'))
                            k = note.split('[')[-1].rstrip(']') if note.startswith('suffix_from:') else None
                            if k is not None and k.isdigit():
                                t['esc_start_k_sum'] += int(k)
                                t['esc_from_first_stop'] += int(k) <= 1
                                t['esc_start_frac_x100_sum'] += round(100 * int(k) / nc)
                            t['esc_targets_sum'] += len(row.get('targets') or ())
                        elif row.get('escalation'):
                            t['escalation_note:' + str(row.get('escalation'))] += 1
                    t['episodes_with_escalation'] += esc_ep
    for t in out.values():
        if t['trials']:
            t['unchanged_share_x1000'] = round(1000 * t['unchanged'] / t['trials'])
        if t['escalations']:
            t['esc_mean_start_k_x10'] = round(10 * t['esc_start_k_sum'] / t['escalations'])
            t['esc_mean_start_frac_x100'] = round(t['esc_start_frac_x100_sum'] / t['escalations'])
            t['esc_mean_targets_x10'] = round(10 * t['esc_targets_sum'] / t['escalations'])
    return {k: dict(v) for k, v in out.items()}


def compact(res):
    """Per variant/condition/arm: S0, delivered successes, rescued, repair calls, to-repair."""
    rows = {}
    for k, t in res['arms'].items():
        v, c, a = k.split('/')
        if t.get('src:not_attempted', 0) == t['n']:
            continue
        s0 = res['s0'].get(f'{v}/{c}', {})
        rows[k] = dict(s0=s0.get('delivered_success'), final=t['delivered_success'],
                       rescued=t.get('pass_rescued_by_repair', 0), to_repair=s0.get('n', 0) - s0.get('kernel_pass', 0),
                       calls=t['calls'], unchanged_share_x1000=(res['traces'].get(k) or {}).get('unchanged_share_x1000'))
    return rows


def main():
    r4 = Path(sys.argv[1]) if len(sys.argv) > 1 else WT / 'results/kernel_v1_live_np_trip_v1_4'
    r3 = Path(sys.argv[2]) if len(sys.argv) > 2 else WT / 'results/kernel_v1_live_np_trip_v1_3'
    res = analyze(r4, 'natural_plan_trip_live_v1_4', WT / 'results/kernel_v1_live_np_trip_v1_4_data/test.json')
    v13 = analyze(r3, 'natural_plan_trip_live_fresh', WT / 'results/kernel_v1_live_np_trip_fresh/test.json')
    a, b = compact(v13), compact(res)
    res['side_by_side_v1_3_v1_4'] = dict(
        note='different records: a comparison between samples, not paired, no statistical test',
        rows={k: dict(v1_3=a.get(k), v1_4=b.get(k)) for k in sorted(set(a) | set(b))})
    res['v1_3_traces'] = v13['traces']
    json.dump(res, sys.stdout, indent=1, default=str)


if __name__ == '__main__':
    main()
