"""Offline model comparison Qwen vs GLM on the same 308 three-day test queries.

Reads only local artifacts: the official per-instance results of both models
(evaluate_qwen308_official.py / evaluate_glm308_official.py), their extraction
analyses, and the GLM transport records for physical totals. Never dispatches.
"""
import argparse, glob, json, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src'), str(ROOT/'scripts')]
from analyze_final_test_campaign import contrast  # noqa: E402

QWEN = ROOT/'results/evaluation/qwen308_official_20261120'
GLM = ROOT/'results/evaluation/glm308_official_20261121'
GLM_RUNS = ROOT/'results/rq0/glm308_scoped_resilient_v1_seed42'
GLM_SHAS = {'4811ea151af632347eae930046723bed03c393f72eae2de91c62001f9c5e4c58': 'block1',
            '03e823addc8a5214d9cea08c70c30043f8963a64f61bdfc613cbe7783885efc5': 'block2',
            '30c7775cb32b8f5086f0752ae3a49d12efcde1b098c38d7060d724f3714d7b55': 'block3',
            'd4f4e6ee3a71d6cc25242306240dc0275d54258ee0d92ea99cae767fc468d774': 'block4',
            '16903551f2d8d72baa01baad04503ed55d5436caa7c56a512ff19383ace4fdcd': 'block5',
            'f0f0d9da71788a92b1e32ca65d479d4780aabe08a5173e5a9d077cf7d6039ed1': 'block6_discarded_429',
            '160ccb471272719af177e872d1d8f7ea744d85fb0e1ca740c9ffd9e04b209860': 'block6_relaunch_stopped',
            'fa31f736063d3bc6c2b5d9631364735b7448e0caa1ee693d4832ea918ab8eb28': 'block6_remaining35'}


def instances(directory):
    official = json.loads((directory/'official-evaluation.json').read_text())
    return official, {name: {r['position']: r for r in json.loads((directory/f'{name}.instances.json').read_text())}
                      for name in official['exports']}


def glm_physical():
    totals = Counter()
    per_run = {}
    for sha, label in GLM_SHAS.items():
        run = Counter()
        for path in glob.glob(str(GLM_RUNS/sha/'transport-attempts'/'*'/'attempt-*-response.json')):
            r = json.loads(Path(path).read_text())
            run['responses'] += 1
            run['input_tokens'] += r.get('input_tokens') or 0
            run['output_tokens'] += r.get('output_tokens') or 0
            run['http_seconds'] += r.get('http_seconds') or 0
            run['finish_length'] += r.get('finish_reason') == 'length'
            run['reasoning_content'] += bool(r.get('has_reasoning_content'))
        run['failures'] = len(glob.glob(str(GLM_RUNS/sha/'transport-attempts'/'*'/'attempt-*-failure.json')))
        per_run[label] = dict(run)
        totals.update(run)
    return dict(totals=dict(totals), per_run=per_run)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    qo, qi = instances(QWEN)
    go, gi = instances(GLM)
    qpop = sorted({p for rows in qo['population']['blocks'].values() for p in rows})
    gpop = sorted({p for rows in go['population']['blocks'].values() for p in rows})
    if qpop != gpop or len(qpop) != 308 or set(qi) != set(gi):
        raise ValueError('populations_or_exports_differ')
    if qo['annotations']['sha256'] != go['annotations']['sha256'] or qo['evaluator']['eval_py_sha256'] != go['evaluator']['eval_py_sha256']:
        raise ValueError('evaluation_setting_differs')
    pop = qpop
    exports = {}
    for name in qi:
        q, g = qi[name], gi[name]
        exports[name] = dict(
            qwen=dict(delivered=sum(q[p]['delivered'] for p in pop), final_pass=sum(q[p]['final_pass'] for p in pop)),
            glm=dict(delivered=sum(g[p]['delivered'] for p in pop), final_pass=sum(g[p]['final_pass'] for p in pop)),
            glm_vs_qwen_final_pass=contrast([(g[p]['final_pass'], q[p]['final_pass']) for p in pop]),
            both_pass=sum(q[p]['final_pass'] and g[p]['final_pass'] for p in pop),
            either_pass=sum(q[p]['final_pass'] or g[p]['final_pass'] for p in pop),
            pass_given_delivered=dict(
                qwen=sum(q[p]['final_pass'] for p in pop)/max(1, sum(q[p]['delivered'] for p in pop)),
                glm=sum(g[p]['final_pass'] for p in pop)/max(1, sum(g[p]['delivered'] for p in pop))),
            delivery_cells=dict(Counter(f"qwen_{'d' if q[p]['delivered'] else 'nd'}|glm_{'d' if g[p]['delivered'] else 'nd'}"
                                        for p in pop)),
            delivered_by_both_pass=dict(
                n=sum(q[p]['delivered'] and g[p]['delivered'] for p in pop),
                qwen=sum(q[p]['delivered'] and g[p]['delivered'] and q[p]['final_pass'] for p in pop),
                glm=sum(q[p]['delivered'] and g[p]['delivered'] and g[p]['final_pass'] for p in pop)))
    best = {}
    for model, inst in (('qwen', qi), ('glm', gi)):
        best[model] = max(((sum(inst[n][p]['final_pass'] for p in pop), n) for n in inst))
    qe = json.loads((ROOT/'docs/reports/qwen308_extraction_accuracy_20261120.metrics.json').read_text())
    ge = json.loads((GLM/'extraction-accuracy.json').read_text())
    extraction = {}
    for model, e in (('qwen', qe), ('glm', ge)):
        extraction[model] = dict(
            raw_all_fields_correct=e['raw']['all_fields_correct'],
            raw_scalars_except_terminal_correct=e['raw']['scalars_except_terminal_correct'],
            raw_constraints_correct=e['raw']['all_constraints_correct'],
            effective_all_fields_correct=e['effective']['all_fields_correct'],
            field_accuracy_raw={f: v['correct'] for f, v in e['raw']['field_accuracy'].items()},
            constraint_errors_raw={f: v['errors'] for f, v in e['raw']['constraints'].items()},
            constraint_errors_effective={f: v['errors'] for f, v in e['effective']['constraints'].items()},
            prefix_errors=e['prefix_errors'], terminal_divergence=e['terminal_divergence']['queries'],
            interpretation_incomplete=e['interpretation_incomplete'],
            nondelivery_causes_d_chain=e['nondelivery_causes']['D-chain'],
            outcome_by_extraction=e['outcome_by_extraction'],
            paired_D_chain_R5_vs_B0=e['paired_D_chain_R5_vs_B0'])
    qwen_pooled = json.loads((ROOT/'docs/reports/qwen308_pooled_20261120.metrics.json').read_text())
    report = dict(scope='Qwen lab-qwen38 vs GLM lab-glm53-fast on the same 308 three-day TravelPlanner test queries; '
                        'official evaluator post hoc; descriptive comparison of two configurations',
                  population=dict(n=308, identical=True), evaluation=dict(annotations=go['annotations'], evaluator=go['evaluator']),
                  exports=exports, best_export=best, extraction=extraction,
                  physical=dict(qwen=qwen_pooled['physical_totals'], glm=glm_physical()))
    with args.output.open('x') as stream:
        json.dump(report, stream, indent=1, ensure_ascii=False); stream.write('\n')
    for name, e in exports.items():
        c = e['glm_vs_qwen_final_pass']
        print(f"{name:20s} Q {e['qwen']['final_pass']:3d}/{e['qwen']['delivered']:3d}  G {e['glm']['final_pass']:3d}/{e['glm']['delivered']:3d}"
              f"  G>Q {c['wins']:3d} Q>G {c['losses']:3d} p={c['exact_two_sided_p']:.3g} both={e['both_pass']} either={e['either_pass']}"
              f"  bothdeliv n={e['delivered_by_both_pass']['n']} q={e['delivered_by_both_pass']['qwen']} g={e['delivered_by_both_pass']['glm']}")
    print(best); print(json.dumps(report['physical']['glm']['totals'])); print(json.dumps(qwen_pooled['physical_totals'])[:600])


if __name__ == '__main__':
    main()
