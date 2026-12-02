"""Run only the self-contained v0.3 deterministic scenario, with sockets denied."""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import socket
import subprocess
from unittest.mock import patch

from autonomous_llm_planning.rq0_v3 import PROTOCOL, json_ready, producers_for, run_episode

ROOT = Path(__file__).resolve().parents[1]


def table(report):
    lines = ['| Strategy | Initial FAIL | Resolved | New FAIL | UNKNOWN | Final | Invalidated | Regenerated | Reused | Executions | Build s | Repair s | Errors |',
             '|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|']
    for arm in report['arms']:
        account = arm['accounting']
        lines.append('| ' + ' | '.join(map(str, [
            arm['strategy'], ', '.join(arm.get('initially_violated', [])),
            ', '.join(arm.get('comparison', {}).get('resolved_constraints', [])),
            ', '.join(arm.get('new_violations', [])) or 'none',
            ', '.join(arm.get('unknown', [])) or 'none',
            arm.get('comparison', {}).get('final_operational_state', 'ERROR'),
            len(account['invalidated'] or []), len(account['regenerated']),
            len(account['reused']) if account['reused'] is not None else 'unknown',
            account['executions'], f"{report['construction_wall_seconds']:.6f}",
            f"{arm['repair_wall_seconds']:.6f}", arm['error'] or 'none'])) + ' |')
    return '\n'.join(lines) + '\n\nCounts include the global manifest. Build is shared, counted once. Official success: NOT_EVALUATED.\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', type=Path, default=ROOT / 'scenarios/rq0_v0_3.json')
    parser.add_argument('--protocol', type=Path, default=ROOT / 'protocols/rq0_pilot_v0_3.json')
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise FileExistsError('Exclusive new output directory required')
    scenario = json.loads(args.scenario.read_text())
    protocol_bytes = args.protocol.read_bytes()
    protocol = json.loads(protocol_bytes)
    if protocol['protocol_id'] != PROTOCOL or protocol['scenario_sha256'] != hashlib.sha256(
            args.scenario.read_bytes()).hexdigest():
        raise ValueError('Protocol/scenario pin mismatch')
    producers, _ = producers_for(scenario)
    expected_budget = dict(api_calls=0, inference_tokens=None, construction_executions=len(producers),
                           max_repair_executions_per_arm=len(producers), interventions_per_arm=1,
                           attempts_per_invalidated_producer=1, retry=False, concurrency=1)
    if (protocol['artifact_contracts'] != json_ready([p.contract() for p in producers])
            or protocol['budget'] != expected_budget):
        raise ValueError('Protocol contracts/budget incompatible with deterministic runner')
    def forbidden(*args, **kwargs):
        raise RuntimeError('RQ0 v0.3 offline: network forbidden')
    with patch.object(socket.socket, 'connect', forbidden), patch.object(socket.socket, 'connect_ex', forbidden), patch(
            'socket.create_connection', forbidden):
        report = json_ready(run_episode(scenario))
    report['protocol_sha256'] = hashlib.sha256(protocol_bytes).hexdigest()
    report['base_commit'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    paths = ['src/autonomous_llm_planning/rq0_v3.py', 'scripts/run_rq0_v3_offline.py',
             'src/autonomous_llm_planning/instrumented_planning.py', 'src/autonomous_llm_planning/task_dag.py',
             'src/autonomous_llm_planning/direct_plan.py', 'src/autonomous_llm_planning/rq0_v2.py',
             'src/autonomous_llm_planning/operational_verifier.py', 'src/autonomous_llm_planning/operational_verifier_v2.py',
             'src/autonomous_llm_planning/rq0.py', 'scenarios/rq0_v0_3.json', 'protocols/rq0_pilot_v0_3.json']
    report['source_sha256'] = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in paths}
    # mkdir is exclusive even if another process created the destination meanwhile.
    args.output_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    def write(name, text):
        with (args.output_dir / name).open('x') as stream:
            stream.write(text)
    write('report.json', json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    write('comparison.md', table(report))
    write('initial.direct.txt', report['assembly']['direct'] + '\n')
    for arm in report['arms']:
        if arm['accepted']:
            write(arm['strategy'] + '.direct.txt', arm['assembly']['direct'] + '\n')
    outputs = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in args.output_dir.iterdir() if p.is_file()}
    write('checksums.json', json.dumps(outputs, indent=2) + '\n')
    print(table(report))
    return 0 if all(a['accepted'] for a in report['arms']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
