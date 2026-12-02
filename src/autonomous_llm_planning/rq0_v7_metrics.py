"""Case-level descriptive metrics and future paired analysis, without dependencies."""
import math
import random


def wilson(successes, total, z=1.959963984540054):
    if type(successes) is not int or type(total) is not int or not 0 <= successes <= total:
        raise ValueError('invalid_binomial_counts')
    if not total:
        return None
    p = successes/total; den = 1+z*z/total
    center = (p+z*z/(2*total))/den
    radius = z*math.sqrt(p*(1-p)/total+z*z/(4*total*total))/den
    return [max(0.0, center-radius), min(1.0, center+radius)]


def paired_interval(left, right, *, seed=20261104, samples=2000):
    if len(left) != len(right) or any(v not in (0, 1) for v in left+right):
        raise ValueError('paired_binary_vectors_required')
    n = len(left)
    if n < 5:
        return dict(n=n, mean_difference=None if not n else sum(b-a for a, b in zip(left, right))/n, ci95=None)
    randomizer = random.Random(seed); differences = [b-a for a, b in zip(left, right)]
    estimates = sorted(sum(randomizer.choice(differences) for _ in range(n))/n for _ in range(samples))
    return dict(n=n, mean_difference=sum(differences)/n, ci95=[estimates[int(samples*.025)], estimates[int(samples*.975)-1]],
                method='paired case bootstrap, fixed seed; not an LLM replication variance estimate')


def check_units(report, *, mandatory=True):
    """Collapse repeated slots of the same evidenced obligation conservatively."""
    units = {}
    for finding in report['findings']:
        if finding.get('mandatory', True) != mandatory or not finding.get('applicable', True):
            continue
        identity = finding.get('unit', finding['id'])
        state = finding['state']
        previous = units.get(identity, 'PASS')
        units[identity] = 'FAIL' if 'FAIL' in (previous, state) else 'UNKNOWN' if 'UNKNOWN' in (previous, state) else 'PASS'
    return units


def coverage(report):
    units = check_units(report)
    counts = {s: sum(v == s for v in units.values()) for s in ('PASS', 'FAIL', 'UNKNOWN')}
    required = set(report.get('required_check_ids', ()))
    present = {f['id'] for f in report['findings'] if f.get('mandatory', True)}
    missing = sorted(required-present)
    total = len(units)+len(missing)
    return dict(mandatory_units=len(units), states=counts, missing_checks=missing,
                observable_units=counts['PASS']+counts['FAIL'],
                observable_fraction=(counts['PASS']+counts['FAIL'])/total if total else None,
                catalogue_complete=report.get('catalogue_complete', False),
                notice='Coverage of the declared catalogue, not of all task semantics; correlated units are not independent samples.')


def operational_success(report):
    covered = coverage(report)
    return (report['state'] == 'PASS' and covered['catalogue_complete'] is True
            and covered['mandatory_units'] > 0 and not covered['missing_checks']
            and covered['states']['FAIL'] == covered['states']['UNKNOWN'] == 0)


def unit_transitions(old, new):
    common = sorted(old.keys() & new.keys())
    return dict(resolved=[k for k in common if old[k] == 'FAIL' and new[k] == 'PASS'],
                regressions=[k for k in common if old[k] == 'PASS' and new[k] == 'FAIL'],
                newly_observed_failures=[k for k in new if new[k] == 'FAIL' and old.get(k) in (None, 'UNKNOWN')],
                evidence_lost=[k for k in common if old[k] in ('PASS', 'FAIL') and new[k] == 'UNKNOWN'],
                unknown_to_pass=[k for k in common if old[k] == 'UNKNOWN' and new[k] == 'PASS'],
                lost_checks=sorted(old.keys()-new.keys()), added_checks=sorted(new.keys()-old.keys()))


def transitions(before, after):
    if (before.get('contract_sha256') != after.get('contract_sha256')
            or before.get('version') != after.get('version')):
        raise ValueError('incomparable_verifier_contracts')
    old = {f['id']: f for f in before['findings']}
    new = {f['id']: f for f in after['findings']}
    mandatory = unit_transitions(check_units(before), check_units(after))
    return dict(resolved=[k for k in sorted(old.keys() & new.keys()) if old[k]['state'] == 'FAIL' and new[k]['state'] == 'PASS'],
                new_violations=[k for k in new if new[k]['state'] == 'FAIL' and (k not in old or old[k]['state'] != 'FAIL')],
                lost_checks=sorted(old.keys()-new.keys()), added_checks=sorted(new.keys()-old.keys()),
                mandatory_units=mandatory,
                diagnostic_units=unit_transitions(check_units(before, mandatory=False), check_units(after, mandatory=False)),
                coverage_before=coverage(before), coverage_after=coverage(after),
                recovery=operational_success(after) and not mandatory['lost_checks'])


def aggregate(report):
    result = dict(denominator_requested=len(report['requested_indices']), processed=len(report['cases']),
                  actual_model_calls=0, actual_tokens=dict(input=None, output=None, reasoning=None),
                  official_success='NOT_EVALUATED', statistical_inference='NOT_ESTIMATED_DRY_RUN', arms={})
    for arm in ('B0', 'D0', 'R0', 'R1', 'R2'):
        attempted = [c['phases'][arm] for c in report['cases'] if arm in c['phases']]
        valid = [p for p in attempted if 'error' not in p]
        data = dict(attempted_cases=len(attempted), completed_mock_constructions=len(valid), errors=len(attempted)-len(valid),
                    structural_valid=sum(p['structural_validity'] is True for p in valid),
                    operational={s: sum(p['verification'] is not None and p['verification']['state'] == s for p in valid) for s in ('PASS', 'FAIL', 'UNKNOWN')},
                    fixture_dispatches=sum(p['fixture_dispatches'] for p in attempted),
                    input_admission_units=sum(p['input_admission_units'] for p in attempted),
                    output_reserved=sum(p['output_reserved'] for p in attempted),
                    invalidated=sum(len(p['invalidated']) for p in valid), regenerated=sum(len(p['regenerated']) for p in valid),
                    reused=sum(len(p['reused']) for p in valid),
                    initial_cost_reference='D0 shared once' if arm.startswith('R') else 'own construction',
                    partial_artifacts=sum(len(p.get('partial_artifacts',[])) for p in attempted),
                    unknown_verification_duration_phases=sum(p.get('verification_seconds') is None for p in attempted),
                    incremental_seconds_known_subtotal=sum(p['producer_seconds']+(p['verification_seconds'] or 0) for p in attempted))
        verified = [p['verification'] for p in valid if p.get('verification')]
        data['verification_coverage'] = dict(
            verified_cases=len(verified),
            observable_mandatory_units=sum(coverage(v)['observable_units'] for v in verified),
            mandatory_units=sum(coverage(v)['mandatory_units'] for v in verified),
            missing_checks=sum(len(coverage(v)['missing_checks']) for v in verified),
            full_operational_successes=sum(operational_success(v) for v in verified))
        if arm.startswith('R'):
            pairs = [(c['phases']['D0']['verification'], c['phases'][arm]['verification']) for c in report['cases']
                     if arm in c['phases'] and 'error' not in c['phases'][arm] and 'error' not in c['phases'].get('D0', {'error':True})]
            deltas = [transitions(a, b) for a, b in pairs]
            eligible = [c for c in report['cases'] if c.get('repair_admission') == 'admitted']
            initial_failures = sum(c['phases'].get('D0', {}).get('verification', {}).get('state') == 'FAIL' for c in report['cases'])
            recoveries = sum(d['recovery'] for d in deltas)
            initial_success = sum(operational_success(c['phases']['D0']['verification']) for c in report['cases']
                                  if c['phases'].get('D0', {}).get('verification'))
            data.update(conditional_initial_failures=len(eligible), completed_pairs=len(pairs),
                        initial_observed_failure_cases=initial_failures, admitted_failure_cases=len(eligible),
                        recovery_rate_all_initial_failures=recoveries/initial_failures if initial_failures else None,
                        failed_or_unfinished_repairs=len(eligible)-len(pairs), recoveries=recoveries,
                        conditional_recovery_rate=recoveries/len(eligible) if eligible else None,
                        overall_success_rate=(initial_success+recoveries)/len(report['requested_indices']) if report['requested_indices'] else None,
                        paired_initial_fixture_dispatches=sum(c['phases']['D0']['fixture_dispatches'] for c in eligible),
                        resolved_check_slots=sum(len(d['resolved']) for d in deltas), new_violated_check_slots=sum(len(d['new_violations']) for d in deltas),
                        resolved_observable_mandatory_units=sum(len(d['mandatory_units']['resolved']) for d in deltas),
                        regressed_mandatory_units=sum(len(d['mandatory_units']['regressions']) for d in deltas),
                        newly_observed_mandatory_failures=sum(len(d['mandatory_units']['newly_observed_failures']) for d in deltas),
                        mandatory_evidence_lost=sum(len(d['mandatory_units']['evidence_lost']) for d in deltas),
                        lost_mandatory_units=sum(len(d['mandatory_units']['lost_checks']) for d in deltas),
                        overall_success_denominator=len(report['requested_indices']),
                        notice='Artificial mock mechanics only. Check slots can be dependent; no strategy efficacy/CI inferred.')
        result['arms'][arm] = data
    return result
