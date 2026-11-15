"""Filter repeated agent updates without hiding device/build lifecycle events."""

import hashlib
import json
from datetime import datetime
from pathlib import Path
import re


def read(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def agent_context(queue, item):
    try:
        relative = Path(item['key']).relative_to(Path(queue) / 'agents')
    except ValueError:
        return None
    parts = relative.parts
    if (len(parts) != 5 or parts[0] not in {'build', 'gpu'}
            or parts[1] != 'inbox' or parts[3] != 'turns' or not parts[4].isdigit()):
        return None
    directory = Path(queue) / 'agents' / Path(*parts[:3])
    return dict(message=read(directory / 'message.json'),
                state=read(directory / 'state.json'), turn=int(parts[4]))


def action_required(item):
    return bool(item.get('action_required') or 'ACTION REQUIRED:' in item['message'])


def recovery_context(queue, item):
    match = re.fullmatch(r'(recover_[0-9a-f]+)(:failed)?', item['key'])
    if not match:
        return None
    directory = Path(queue) / 'recovery_tasks' / match[1]
    plan = read(directory / 'plan.json')
    context = plan.get('context', {})
    if plan.get('kind') != 'recover' or not context.get('attempt'):
        return None
    receipt = read(directory / 'receipt.json')
    state = read(directory / 'state.json')
    error = receipt.get('error') or state.get('error')
    if not isinstance(error, str) or not error.strip():
        error = item.get('original_message', item['message']).split(str(directory))[0].strip()
    return dict(id=match[1], failed=bool(match[2]), attempt=context['attempt'],
                variant=context.get('variant', {}).get('id', 'GPU'),
                stage=receipt.get('stage', 'recovery'), error=error[:600])


def recovery_failure_identity(queue, item):
    context = recovery_context(queue, item)
    if not context or not context['failed'] or action_required(item):
        return None
    fields = [context['attempt'], context['stage'], context['error']]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def delivery_message(queue, item):
    context = recovery_context(queue, item)
    if not context or not context['failed'] or action_required(item):
        return item['message']
    timestamp = datetime.fromtimestamp(item['occurred_at']).astimezone().strftime('%H:%M:%S %Z')
    return (f"[BENCHMARK AGENT] {context['variant']} recovery attempt {context['id']} "
            f"failed at {timestamp}, stage {context['stage']}: {context['error']}. "
            "Benchmark remains blocked; details are in worker activity.")


def suppression_reason(queue, item):
    recovery = recovery_context(queue, item)
    if recovery and not recovery['failed'] and not action_required(item):
        return 'recovery_retry_queued_activity_only'
    context = agent_context(queue, item)
    if context is None:
        return None
    state = context['state']
    if state.get('status') == 'superseded':
        return 'superseded_agent_instruction'
    if state.get('turns', 0) > context['turn']:
        return 'obsolete_agent_turn'
    if not action_required(item):
        # Turn summaries describe reasoning progress. The build/benchmark worker
        # emits separate lifecycle events for actual starts, failures and results.
        return 'agent_summary_activity_only'
    return None


def attention_identity(queue, item):
    """Same requested action in the same failed-attempt episode, across agents."""
    if not action_required(item):
        return None
    context = agent_context(queue, item)
    if not context or not context['message'].get('campaign'):
        return None
    campaign = Path(context['message']['campaign'])
    if campaign.parent != Path(queue) / 'experiments':
        return None
    state = read(campaign / 'state.json')
    # Capture the episode at delivery time; future episodes must notify again.
    episode = state.get('recovery_episode') or state.get('evidence')
    if not episode:
        episode = 'revision:' + str(state.get('revision'))
    body = item['message'].split('ACTION REQUIRED:', 1)[-1].strip().lower()
    body = re.sub(r'\s+', ' ', body)
    if re.search(r'\b(?:authorize|authorise|approve)\b.{0,180}\breboot\b', body):
        action = 'authorize_host_reboot'
    else:
        # Unknown requests require exact text equality: do not guess whether two
        # different credential/booking/failure requests mean the same thing.
        action = body
    return hashlib.sha256(json.dumps([str(campaign), str(episode), action]).encode()).hexdigest()
