"""Single train diagnostic: rerun the three historical D-auto day bundles."""
import argparse
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import time
from tempfile import TemporaryDirectory

from autonomous_llm_planning.adapters.travelplanner import phase_b_pilot
from autonomous_llm_planning.core.engine import Engine
from autonomous_llm_planning.core.repair import _Writer
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import restore_registry
from autonomous_llm_planning.rq0_v4_runner import write_exclusive
from autonomous_llm_planning.rq0_v7_campaign import admission_units

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'results/rq0/v4_3/budget_train33_probe'
TARGETS = ('bundle:01', 'bundle:02', 'bundle:03')


def setup():
    adapter, prepared, initial = phase_b_pilot.base_s0(33, 'D-auto')
    engine = Engine(adapter)
    registry = restore_registry(initial['snapshot'])
    graph = engine.graph(registry, True)
    invalid = registry.invalidate(TARGETS).identities
    order = tuple(n for n in graph if n.identity in invalid)
    assert tuple(n.identity for n in order if engine.is_generative(n)) == TARGETS
    frozen = dict(version=1, split='train', row=33, condition='D-auto',
                  treatment='remove only the budget parent from each bundle invocation',
                  prepared_sha256=checksum(prepared), snapshot_sha256=checksum(initial['snapshot']),
                  graph_sha256=checksum([n.contract() for n in graph]),
                  runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  code_hashes=adapter.code_hashes(), model=adapter.model_id,
                  max_calls=3, max_output_tokens=3*adapter.caps['day_bundle'],
                  request_timeout_seconds=engine.transport.REQUEST_SECONDS, seconds=120, retry=False)
    return adapter, engine, prepared, registry, order, frozen


def execute(state, directory, *, mock):
    adapter, engine, prepared, registry, order, frozen = state
    public = prepared['public']
    io = _Writer(directory)
    io.put('manifest.json', frozen)
    deadline = io.phase(frozen['seconds'])
    calls = 0
    for node in order:
        version = registry.current()[node.identity].version+1
        if engine.is_generative(node):
            node = replace(node, parents=tuple(p for p in node.parents if p != 'budget'))
            request = engine.request_for(node, registry, public, fresh=lambda r: None)
            assert 'budget' not in request['body']['inputs']
            assert 'trip ceiling minus transport and lodging' in request['payload']['messages'][0]['content']
            stem = node.identity.replace(':', '_')
            io.put(stem+'-request.json', request)
            remaining = min(engine.transport.REQUEST_SECONDS, deadline-time.time())
            if remaining <= 0:
                raise RuntimeError('deadline_before_dispatch')
            with io.claim(calls, node.identity, checksum(frozen)) as claim:
                claim.transition('sending', attempts=1, request_sha256=checksum(request),
                                 authorization_sha256=checksum(frozen), mode='QUALIFICATION' if mock else 'LIVE',
                                 output_reserved=adapter.caps[node.kind],
                                 input_units=admission_units(request['payload']['messages']),
                                 deadline_unix=deadline, retry=False)
                try:
                    response = (json.loads((adapter.live_root/'B'/f'{stem}-response.json').read_text())
                                if mock else engine.transport.exchange(request, remaining))
                    io.put(stem+'-response.json', response)
                    value = adapter.validate_output(node, response, registry, public)
                    art = engine.artifact(node, value, registry, request['body']['external'],
                                          request=request, response=response, version=version,
                                          mode='LIVE')
                    io.put(stem+'-artifact.json', asdict(art))
                    claim.transition('completed', status='success')
                except BaseException as error:
                    claim.transition('uncertain' if getattr(error, 'uncertain', True) else 'completed',
                                     status='error', error_kind=type(error).__name__)
                    raise
            calls += 1
        else:
            value, external = adapter.deterministic(node, registry, public)
            art = engine.artifact(node, value, registry, external, version=version)
        registry = registry.append(art)
    adapter.assert_fresh(registry)
    _, export, files = adapter.finalize(registry, public)
    for name, value in files.items():
        io.put(name, value)
    io.put('result.json', dict(calls=calls, model_posts=0 if mock else calls, export=export))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('qualify', 'freeze', 'run'))
    parser.add_argument('--authorize-sha256')
    args = parser.parse_args()
    state = setup()
    frozen = state[-1]
    OUT.mkdir(parents=True, exist_ok=True)
    if args.action == 'qualify':
        with TemporaryDirectory(dir=OUT) as work:
            execute(state, Path(work)/'mock', mock=True)
    elif args.action == 'freeze':
        write_exclusive(OUT/'manifest.json', frozen)
    else:
        if (args.authorize_sha256 != checksum(frozen)
                or json.loads((OUT/'manifest.json').read_text()) != frozen):
            raise ValueError('authorization_or_manifest_mismatch')
        execute(state, OUT/'live', mock=False)
    print(checksum(frozen))


if __name__ == '__main__':
    main()
