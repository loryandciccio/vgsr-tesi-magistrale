"""Compare the operational verifier (RECOVERED) with the official evaluator on the Qwen 308 plans.

Offline only. Reads the official per-instance results written by
evaluate_qwen308_official.py and the per-query operational analyses of the three
blocks. Reports agreement matrices and paired contrasts on official Final Pass.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src'), str(ROOT/'scripts')]
from analyze_final_test_campaign import contrast  # noqa: E402

BLOCKS = ('6cad1012b50b0b97ef5bbe19eee5a6c880f4440973711180fc20f248293627db',
          '7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b',
          'd1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e')
PAIRS = [('D-auto-R5', 'D-auto-global'), ('D-chain-R5', 'D-chain-global'), ('D-auto-R5', 'D-auto-R4'),
         ('D-chain-R5', 'D-chain-R4'), ('D-auto-R4', 'D-auto-R1'), ('D-chain-R4', 'D-chain-R1'),
         ('D-auto-R5', 'D-auto-initial'), ('D-chain-R5', 'D-chain-initial'), ('D-chain-initial', 'D-fixed-initial'),
         ('D-auto-initial', 'D-chain-initial'), ('D-chain-initial', 'B0-initial'), ('D-auto-R5', 'B0-initial'),
         ('D-chain-R5', 'B0-initial')]


def local_outcomes():
    """Operational RECOVERED per export name and query index (repair: initial RECOVERED or arm recovered)."""
    result = {}
    for sha in BLOCKS:
        analysis = json.loads((ROOT/'results/rq0/final_test'/f'{sha}-supervision/offline-analysis/'
                               'operational-analysis.json').read_text())
        for query in analysis['queries']:
            for condition, built in query['conditions'].items():
                initial = built['outcome'] == 'RECOVERED'
                result.setdefault(f'{condition}-initial', {})[query['query_index']] = dict(
                    recovered=initial, delivered=built['delivered'], outcome=built['outcome'])
                for arm, branch in built['arms'].items():
                    result.setdefault(f'{condition}-{arm}', {})[query['query_index']] = dict(
                        recovered=initial or branch['recovered'], delivered=built['delivered'],
                        outcome='RECOVERED' if initial or branch['recovered'] else built['outcome'])
            # Non-eligible states keep their initial plan in repair exports.
            for condition in ('D-chain', 'D-auto'):
                built = query['conditions'][condition]
                for arm in ('R1', 'R2', 'R4', 'R5', 'global'):
                    result.setdefault(f'{condition}-{arm}', {}).setdefault(query['query_index'], dict(
                        recovered=built['outcome'] == 'RECOVERED', delivered=built['delivered'],
                        outcome=built['outcome']))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--official-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    official = json.loads((args.official_dir/'official-evaluation.json').read_text())
    local = local_outcomes()
    instances = {name: {r['position']: r for r in json.loads((args.official_dir/f'{name}.instances.json').read_text())}
                 for name in official['exports']}
    population = sorted(p for rows in official['population']['blocks'].values() for p in rows)
    agreement = {}
    for name in official['exports']:
        cells = Counter()
        disagreements = []
        for p in population:
            mine, theirs = local[name][p], instances[name][p]
            if mine['delivered'] != theirs['delivered']:
                raise ValueError(f'{name}:{p} delivery mismatch between local and official')
            cells[(mine['recovered'], theirs['final_pass'])] += 1
            if mine['recovered'] != theirs['final_pass']:
                failed = sorted(k for box in ('commonsense', 'hard') for k, v in (theirs[box] or {}).items()
                                if v is False)
                disagreements.append(dict(position=p, local=mine['outcome'], official_final=theirs['final_pass'],
                                          official_failed_rules=failed,
                                          hard_evaluated=theirs['hard_evaluated']))
        recovered_total = cells[(True, True)] + cells[(True, False)]
        agreement[name] = dict(
            local_recovered_official_pass=cells[(True, True)], local_recovered_official_fail=cells[(True, False)],
            local_not_recovered_official_pass=cells[(False, True)],
            local_not_recovered_official_fail=cells[(False, False)],
            agreement=(cells[(True, True)]+cells[(False, False)])/len(population),
            official_pass_given_local_recovered=(cells[(True, True)]/recovered_total) if recovered_total else None,
            failed_rules_when_local_recovered=dict(Counter(r for d in disagreements if d['local'] == 'RECOVERED'
                                                           for r in d['official_failed_rules'])),
            disagreements=disagreements)
    contrasts = {}
    for a, b in PAIRS:
        pairs = [(instances[a][p]['final_pass'], instances[b][p]['final_pass']) for p in population]
        contrasts[f'{a}_vs_{b}'] = dict(official_final_pass=contrast(pairs))
        commonsense = [(instances[a][p]['commonsense_pass'], instances[b][p]['commonsense_pass']) for p in population]
        contrasts[f'{a}_vs_{b}']['official_commonsense_macro'] = contrast(commonsense)
    summary = {}
    for name, entry in official['exports'].items():
        s = entry['subset_308']
        summary[name] = dict(
            delivered=s['delivered'], operational_recovered=sum(local[name][p]['recovered'] for p in population),
            official_commonsense_macro=s['commonsense_macro']['passed'], official_hard_macro=s['hard_macro']['passed'],
            official_final_pass=s['final_pass']['passed'],
            official_commonsense_micro=s['commonsense_micro'], official_hard_micro=s['hard_micro'],
            official_full_test_final_pass_rate=entry['official_full_test']['Final Pass Rate'],
            per_block_final_pass={b: v['final_pass']['passed'] for b, v in entry['per_block'].items()})
    report = dict(scope='Qwen 308 three-day test queries; operational verifier vs official evaluator; descriptive',
                  official_setting=official['input_setting'], annotations=official['annotations'],
                  evaluator=official['evaluator'], summary=summary, agreement=agreement,
                  paired_contrasts_on_308=contrasts)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=1)
        stream.write('\n')
    for name, row in summary.items():
        ag = agreement[name]
        print(f"{name:18s} deliv={row['delivered']:3d} local={row['operational_recovered']:3d} "
              f"cs={row['official_commonsense_macro']:3d} hard={row['official_hard_macro']:3d} "
              f"final={row['official_final_pass']:3d} FPR1000={row['official_full_test_final_pass_rate']:.3f} "
              f"TT={ag['local_recovered_official_pass']} TF={ag['local_recovered_official_fail']} "
              f"FT={ag['local_not_recovered_official_pass']} blocks={row['per_block_final_pass']}")
    for key, value in contrasts.items():
        c = value['official_final_pass']
        print(key, c['wins'], c['losses'], c['ties'], '%.3g' % c['exact_two_sided_p'])


if __name__ == '__main__':
    main()
