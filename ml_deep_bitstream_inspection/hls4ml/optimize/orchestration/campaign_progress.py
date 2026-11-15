"""Read-only benchmark progress, separate from supervisor liveness."""
import json
from pathlib import Path
import time


def read_json(path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        # Writers may be publishing a file, or NFS may not expose it yet.
        return default


def timestamp(value):
    if value is None:
        return 'not recorded'
    age = max(0, int(time.time() - value))
    return time.strftime('%H:%M:%S %Z', time.localtime(value)) + f' ({age}s ago)'


def modified(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def last_journal_event(path):
    try:
        with path.open('rb') as handle:
            size = handle.seek(0, 2)
            start = max(0, size - 65536)
            handle.seek(start)
            lines = handle.read().splitlines()
        if start:
            lines = lines[1:]
        for line in reversed(lines):
            try:
                record = json.loads(line)
                if isinstance(record, dict):
                    return record
            except ValueError:
                continue
    except OSError:
        pass
    return {}


def task_progress(task):
    task = Path(task)
    claim = read_json(task / 'claim.json', {})
    if not claim.get('attempt'):
        return ['Progress: waiting for the session claim to become visible']
    attempt = Path(claim['attempt'])
    status = read_json(attempt / 'status.json', {})
    heartbeat = read_json(task / 'heartbeat.json', {})
    lines = [f"Stage: {status.get('stage', heartbeat.get('stage', status.get('status', 'starting')))}",
             'Worker heartbeat: ' + timestamp(heartbeat.get('at', status.get('heartbeat')))]
    for path in sorted(attempt.glob('*/status.json')):
        record = read_json(path, {})
        if str(record.get('status', '')).startswith(('failed', 'unsafe')):
            lines.append(f"FAILURE: {path.parent.name}: {record['status']} — {timestamp(modified(path))}")
            if record.get('error'):
                lines.append('  Reason: ' + str(record['error']))
            if record.get('safe') is False:
                lines.append('  Drain unproven; mappings retained. A live heartbeat is not benchmark progress.')
    completed = []
    for path in sorted(attempt.glob('*/exit.json')):
        result = read_json(path, {})
        code = result.get('returncode')
        if code is None:
            continue
        label = 'passed' if code == 0 else f'FAILED (exit {code})'
        at = result.get('finished_at', modified(path))
        lines.append(f'  {path.parent.name}: {label} — {timestamp(at)}')
        if code == 0 and at is not None:
            completed.append((at, path.parent.name))
    checks = [
        ('GPU-only validation', 'gpu_only/gpu_gate.json'),
        ('Changing-input qualification', 'changing_inputs/status.json'),
        ('Prequeue trace audit', 'changing_inputs/trace_audit.json'),
        ('Reset/rearm', 'changing_inputs/reset.json'),
        ('Measurement batch', 'measurements/status.json'),
        ('Postcollection qualification', 'postcollection/status.json'),
    ]
    for label, relative in checks:
        path = attempt / relative
        record = read_json(path, {})
        if not record.get('status'):
            continue
        at = modified(path)
        count = f"; {record['trials']} trials" if isinstance(record.get('trials'), int) else ''
        lines.append(f"  {label}: {record['status']}{count} — {timestamp(at)}")
        if record['status'] == 'passed' and at is not None:
            completed.append((at, label))
    rows_path = attempt / 'measurements/trials.json'
    rows = read_json(rows_path)
    definition = read_json(Path(claim['run']) / 'definition.json', {})
    protocol = definition.get('protocol', {})
    inputs = len(definition.get('inputs', []))
    if isinstance(rows, list):
        valid = [row for row in rows if row.get('valid') is True]
        measured = sum(row.get('warmup') is False for row in valid)
        warmups = sum(row.get('warmup') is True for row in valid)
        target = inputs * protocol.get('repetitions', 0)
        warmup_target = inputs * protocol.get('warmups', 0)
        lines.append(f'Validated measurements: {measured}/{target}; warmups: {warmups}/{warmup_target}')
        at = modified(rows_path)
        lines.append('Validated checkpoint: ' + timestamp(at))
        if valid and at is not None:
            completed.append((at, 'validated measurement checkpoint'))
    collect_output = read_json(attempt / '03_collect/output.json', {})
    if not isinstance(rows, list) and collect_output.get('status') == 'passed':
        lines.append(f"Collection completed: {collect_output.get('trials', 'unknown')} total trials (including warmups)")
    journal = attempt / 'measurements/trial_journal.jsonl'
    record = last_journal_event(journal)
    if record:
        lines.append(f"Latest trial activity: {record.get('event', 'record')}"
                     f"; input={record.get('input', '?')}; repetition={record.get('repetition', '?')}"
                     f" — {timestamp(modified(journal))}")
        # A begun/drained trial is activity, not yet a validated measurement.
    if completed:
        at, label = max(completed)
        lines.append('Last completed progress: ' + label + ' — ' + timestamp(at))
    log_paths = [*attempt.glob('*.log'), *attempt.glob('*/*.log')]
    logs = [(at, path) for path in log_paths if (at := modified(path)) is not None]
    if logs:
        at, path = max(logs, key=lambda item: item[0])
        lines.append(f'Last log activity: {path.relative_to(attempt)} — {timestamp(at)} (not proof of completion)')
    lines.append('Attempt logs: ' + str(attempt))
    if definition.get('report', {}).get('scientific_admission') == 'provisional':
        lines.append('Scientific status: provisional; not admitted to primary results')
    return lines
