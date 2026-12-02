"""Paired train dry-runs and forecasts. No credentials, network, or live flags."""
import argparse
from pathlib import Path

from autonomous_llm_planning import rq0_v7_dag as fine, rq0_v8_dag as compact
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive
from autonomous_llm_planning.rq0_v8_experiment import Experiment, summarize

ROOT = Path(__file__).resolve().parents[1]


def forecast(report, experiment):
    rows = []
    for case in report['cases']:
        i = case['index']; graphs = {}
        for granularity in ('fine','compact'):
            directory = experiment.directory/f'cases/{i}/{granularity}/D0'
            snapshot = strict_json((directory/'partial-or-final-snapshot.json').read_text())
            values = {a['identity']:strict_json(a['value_json']) for a in snapshot['history']}
            spec = values['specification']; route = values['segments']['data']['days']
            nodes = fine.topology(spec) if granularity == 'fine' else compact.topology(spec,route)
            gen = fine.GEN if granularity == 'fine' else compact.GEN
            legs,stays = compact.layout(route)
            graphs[granularity] = dict(generative=sum(n.kind in gen for n in nodes),artifacts=len(nodes),
                                      days=spec['days'],legs=len(legs),stays=len(stays))
        rows.append(dict(index=i,graphs=graphs))
    stages = {}
    for stage,indices in experiment.protocol['cohorts'].items():
        subset = [r for r in rows if r['index'] in indices]
        if len(subset) != len(indices):
            continue
        wallets = [experiment.pin['reservations'][str(i)] for i in indices]
        construction = {g:sum(r['graphs'][g]['generative'] for r in subset) for g in ('fine','compact')}
        # Scenario forecasts use frozen mock topology; not a forecast of Qwen's
        # selected routes, correctness, server tokenization or latency.
        stages[stage] = dict(cases=len(indices),initial_calls=construction,
                            fixed_topology_all_arm_upper={g:4*n for g,n in construction.items()},
                            paired_topology_call_upper=len(indices)+4*sum(construction.values()),
                            escrow_calls=sum(sum(w['calls'] for w in experiment.pin['escrow'][str(i)].values()) for i in indices),
                            escrow_input_units=sum(sum(w['input_units'] for w in experiment.pin['escrow'][str(i)].values()) for i in indices),
                            escrow_output_reserved=sum(sum(w['output_reserved'] for w in experiment.pin['escrow'][str(i)].values()) for i in indices),
                            direct_output_reserved=sum(w['direct']['output_reserved'] for w in wallets),
                            one_architecture_escrow={g:dict(calls=sum(4*w['construction']['calls']+1 for w in wallets),
                                   output_reserved=sum(4*w['construction']['output_reserved']+w['direct']['output_reserved'] for w in wallets)) for g in ('fine','compact')})
    return dict(topologies=rows,stages=stages,notice='Scenario only; topology counted, not 3+2C+D assumed. Hard escrow reserves fine G for each phase in either granularity; actual repairs can cost less. Input units are not tokens. Monetary prices and server usage unknown.')


def main():
    import socket
    def forbidden(*args, **kwargs):
        raise RuntimeError('v0.8 offline comparison: network forbidden')
    socket.socket.connect = forbidden
    socket.socket.connect_ex = forbidden
    socket.create_connection = forbidden
    socket.getaddrinfo = forbidden
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,required=True)
    parser.add_argument('--protocol',type=Path,default=ROOT/'protocols/rq0_granularity_v0_8_offline.json')
    args=parser.parse_args();protocol=strict_json(args.protocol.read_text())
    args.output_dir.mkdir(parents=True,exist_ok=False)
    summaries={};reports={}
    for stage in ('pilot','intermediate','full'):
        experiment=Experiment(args.output_dir/'campaign',ROOT/'data/travelplanner/train.csv',protocol)
        report=experiment.run(stage);reports[stage]=report;summaries[stage]=summarize(report)
        write_exclusive(args.output_dir/f'{stage}.json',report)
        write_exclusive(args.output_dir/f'{stage}-summary.json',summaries[stage])
        print(stage,dict(new_dispatches=report['new_dispatches'],summary_sha256=checksum(summaries[stage])),flush=True)
    write_exclusive(args.output_dir/'forecasts.json',forecast(reports['full'],experiment))
    replay=Experiment(args.output_dir/'campaign',ROOT/'data/travelplanner/train.csv',protocol).run('full')
    if replay['new_dispatches'] != 0 or summarize(replay) != summaries['full']:
        raise ValueError('paired_replay_failed')
    write_exclusive(args.output_dir/'replay-check.json',dict(new_dispatches=0,replayed_artifacts=replay['replayed_artifacts'],summary_sha256=checksum(summaries['full'])))
    print('replay',dict(new_dispatches=0,replayed_artifacts=replay['replayed_artifacts']),flush=True)


if __name__ == '__main__':
    main()
