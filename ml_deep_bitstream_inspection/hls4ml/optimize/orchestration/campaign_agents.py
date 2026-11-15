"""Two host-local reasoning loops, communicating through an audited NFS mailbox.

Agents prepare repairs; the existing worker and campaign contracts still control
device execution and promotion. Conversation events are public activity, never
model reasoning. Hardware commands must outlive neither their lease nor booking.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import time
import uuid

from campaign_common import (
    DEFAULT_QUEUE, HERE, REPO, deliver, event, lock, python_command, read,
    save, sha, snapshot, spawn_record, tree,
)
from runner import alive

ROLES = {"build", "gpu"}
TURN_SECONDS = 600
POLL_SECONDS = 5
MAX_FOLLOWUPS = 2


def role_root(queue, role):
    if role not in ROLES:
        raise ValueError("Agent role must be build or gpu")
    return Path(queue) / "agents" / role


def campaign_root(queue, campaign):
    if not campaign:
        return None
    base = (Path(queue) / "experiments").resolve()
    path = Path(campaign)
    if not path.is_absolute():
        path = base / path
    path = path.resolve(strict=True)
    if path.parent != base or not (path / "state.json").is_file():
        raise ValueError("Unknown campaign in this queue")
    return path


def public_text(value):
    """Conservative presentation filter; raw logs are not a dashboard endpoint."""
    text = str(value)
    text = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+", r"\1[REDACTED]", text)
    text = re.sub(r"(?i)((?:[\w-]*(?:token|password|secret|api_key)|COYOTE_BENCH_OWNER)"
                  r"[\"']?\s*[:=]\s*[\"']?)[^\s,\"'}]+", r"\1[REDACTED]", text)
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}\b", "[REDACTED]", text)
    return text[:16000]


def append_event(queue, role, kind, text, **fields):
    root = role_root(queue, role)
    with lock(root / "events.lock", wait=True):
        index = read(root / "event_index.json", {"last": 0})["last"] + 1
        value = dict(id=index, type=kind, text=public_text(text), at=time.time(),
                     sender=fields.pop("sender", role), recipient=role, **fields)
        save(root / "events" / f"{index:012d}.json", value)
        save(root / "event_index.json", {"last": index})
    return value


def submit_message(queue, role, text, campaign=None, request_id=None, sender="user"):
    root = role_root(queue, role)
    if not isinstance(text, str) or not text.strip() or len(text.encode()) > 6000:
        raise ValueError("Instructions must contain 1–6000 UTF-8 bytes")
    if sender not in {"user", "build", "gpu", "coordinator"}:
        raise ValueError("Invalid sender")
    campaign = campaign_root(queue, campaign)
    if request_id is not None and (not isinstance(request_id, str) or len(request_id) > 200):
        raise ValueError("Invalid request ID")
    key = request_id or uuid.uuid4().hex
    identifier = hashlib.sha256((sender + ":" + key).encode()).hexdigest()[:32]
    message = dict(id=identifier, role=role, sender=sender, text=text,
                   campaign=str(campaign) if campaign else None, request_id=key)
    target = root / "inbox" / identifier
    with lock(root / "inbox.lock", wait=True):
        previous = read(target / "message.json", {})
        if previous:
            if any(previous.get(k) != v for k, v in message.items()):
                raise ValueError("Request ID already used with different instructions")
        else:
            save(target / "message.json", dict(message, at=time.time()))
            append_event(queue, role, "message", text, sender=sender,
                         campaign=message["campaign"], message_id=identifier)
            save(target / "state.json", dict(status="queued", at=time.time()))
    return dict(id=identifier, role=role, status=read(target / "state.json")["status"])


def pending_order(directory):
    """Fresh user steering precedes revived old work; internal work stays FIFO."""
    message = read(directory / "message.json")
    if message["sender"] == "user":
        return (0, -message["at"])
    return (1, message["at"])


def recent_user_orders(queue, role, campaign):
    orders = []
    for directory in (role_root(queue, role) / "inbox").glob("*"):
        message = read(directory / "message.json", {})
        state = read(directory / "state.json", {})
        if (message.get("sender") == "user" and message.get("campaign") == campaign
                and state.get("status") != "superseded"):
            orders.append(message)
    return sorted(orders, key=lambda message: message["at"])[-8:]


def supersede_messages(queue, role, identifiers, replacement):
    """Retire obsolete instructions explicitly, without interrupting active work."""
    inbox = role_root(queue, role) / "inbox"
    with lock(role_root(queue, role) / "inbox.lock", wait=True):
        if any(not re.fullmatch(r"[0-9a-f]{32}", value)
               for value in [replacement, *identifiers]):
            raise ValueError("Invalid message identifier")
        newer = read(inbox / replacement / "message.json")
        if newer["sender"] != "user" or replacement in identifiers:
            raise ValueError("Replacement must be a separate user order")
        candidates = []
        for identifier in identifiers:
            directory = inbox / identifier
            message = read(directory / "message.json")
            state = read(directory / "state.json")
            if message.get("campaign") != newer.get("campaign"):
                raise ValueError("Cannot supersede another campaign's work")
            if state["status"] == "running":
                raise ValueError("Do not supersede an active turn")
            candidates.append((directory, state))
        for directory, state in candidates:
            receipt = dict(at=time.time(), replacement=replacement, previous_state=state)
            save(directory / "supersession.json", receipt)
            save(directory / "state.json", dict(state, status="superseded",
                                                superseded_by=replacement, at=receipt["at"]))
            append_event(queue, role, "status", "Obsolete instruction superseded by newer user direction",
                         message_id=directory.name, replacement=replacement)


def conversations(queue, role, after=0):
    root = role_root(queue, role)
    after = int(after)
    if after < 0:
        raise ValueError("Negative conversation cursor")
    last = read(root / "event_index.json", {"last": 0})["last"]
    events = []
    for index in range(after + 1, min(last, after + 200) + 1):
        value = read(root / "events" / f"{index:012d}.json", {})
        if value:
            value["text"] = public_text(value.get("text", ""))
            events.append(value)
    status = read(root / "status.json", dict(role=role, status="not_started"))
    if status.get("at") and time.time() - status["at"] > 30:
        status = dict(status, stale=True)
    return dict(events=events, cursor=events[-1]["id"] if events else after, status=status)


def local_root(role):
    root = Path(f"/tmp/coyote-agents-{os.getuid()}")
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise RuntimeError("Agent runtime requires a private user-owned local directory")
    directory = root / role
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def reservation_for(queue, local):
    if local is None:
        raise RuntimeError("GPU agent requires the existing booked worker")
    local = Path(local).resolve(strict=True)
    reservation = read(local / "reservation.json")
    config = read(Path(queue) / "config.json")
    if socket.gethostname() != config["benchmark_host"] or reservation["host"] != socket.gethostname():
        raise RuntimeError("GPU agent must run on the booked GPU host")
    if Path(reservation["queue"]).resolve() != Path(queue).resolve():
        raise RuntimeError("Booking belongs to a different queue")
    if (local / "terminal.json").exists() or (local / "STOP").exists():
        raise RuntimeError("Worker is stopping or stopped; preserve existing recovery/deadline")
    if not alive(read(local / "supervisor.json", {})):
        raise RuntimeError("Booking watchdog is not alive")
    remaining = min(reservation["deadline"] - time.time(),
                    reservation["monotonic_deadline"] - time.monotonic())
    if remaining <= reservation["cleanup_seconds"] + 30:
        raise RuntimeError("Insufficient booking time before cleanup")
    return reservation


def enabled(queue, role):
    config = read(Path(queue) / 'config.json')
    return config.get('host_agents_enabled_by_role', {}).get(
        role, config.get('host_agents_enabled', False))


def start(queue, role, local=None, *, resume=False):
    config = read(Path(queue) / "config.json")
    expected = config["benchmark_host" if role == "gpu" else "build_host"]
    if socket.gethostname() != expected:
        raise RuntimeError("Start this agent on " + expected)
    runtime = local_root(role)
    reservation = reservation_for(queue, local) if role == "gpu" else None
    with lock(runtime / "start.lock", wait=True):
        if resume:
            with lock(Path(queue) / 'queue.lock', wait=True):
                config = read(Path(queue) / 'config.json')
                config.setdefault('host_agents_enabled_by_role', {})[role] = True
                save(Path(queue) / 'config.json', config)
                (role_root(queue, role) / 'PAUSED.json').unlink(missing_ok=True)
            (runtime / 'launch_guard.json').unlink(missing_ok=True)
        elif (role_root(queue, role) / 'PAUSED.json').exists():
            return None
        previous = read(runtime / "current.json", {})
        if previous and alive(read(Path(previous["directory"]) / "launch.json", {})):
            if previous.get("reservation") != (reservation or {}).get("id"):
                raise RuntimeError("Previous agent belongs to a different live booking")
            guard = read(runtime / 'launch_guard.json', {})
            if guard and time.time() - guard['last_launch_at'] >= 60:
                save(runtime / 'launch_guard.json', dict(guard, launches=0))
            return Path(previous["directory"])
        now = time.time()
        guard = read(runtime / 'launch_guard.json', {})
        if guard.get('reservation') != (reservation or {}).get('id'):
            guard = {}
        # An established controller may be restarted normally. Rapid exits get
        # backoff and a finite cap, never a new process on every worker poll.
        if guard and now - guard['last_launch_at'] >= 60:
            previous_log = Path(previous['directory']) / 'supervisor.log'
            if previous_log.exists() and previous_log.stat().st_mtime - guard['last_launch_at'] >= 60:
                guard = {}
        if guard.get('launches', 0) >= 3:
            save(role_root(queue, role) / 'status.json', dict(role=role, status='restart_blocked',
                 at=now, reason='Three rapid controller exits; repair source before explicit restart'))
            return Path(previous['directory'])
        if guard and now - guard['last_launch_at'] < 30:
            return Path(previous['directory'])
        key = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8]
        directory = role_root(queue, role) / "controllers" / key
        env = dict(os.environ)
        command = python_command(HERE / "campaign_agents.py", "--queue", queue,
                                 "run", "--role", role)
        if reservation:
            env.update(COYOTE_BENCH_OWNER=reservation["token"],
                       COYOTE_BENCH_LOCAL=str(local),
                       COYOTE_BENCH_DEADLINE=str(reservation["deadline"]))
            command.extend(["--local", str(local)])
        spawn_record(directory, command, REPO, env)
        save(runtime / "current.json", dict(directory=str(directory),
                                            reservation=(reservation or {}).get("id")))
        save(runtime / 'launch_guard.json', dict(reservation=(reservation or {}).get('id'),
             last_launch_at=now, launches=guard.get('launches', 0) + 1))
        event(queue, str(directory), f"{role.title()} reasoning agent started: {directory}",
              agent="benchmark" if role == "gpu" else "build")
        return directory


def gpu_owned(root):
    return read(Path(root) / "agent_policy.json", {}).get("runtime_owner") == "gpu"


def observe(queue):
    """Deduplicated failure discovery does not depend on correction budgets."""
    for root in sorted((Path(queue) / "experiments").glob("*")):
        if not gpu_owned(root):
            continue
        state = read(root / "state.json", {})
        if state.get("superseded_by") or state.get("phase") in {"cancelled", "complete", "complete_provisional"}:
            continue
        revision = state.get("revision", 0)
        for task in sorted((root / "tasks").glob(f"{revision:03d}_*")):
            result = read(task / "result.json", {})
            claim = read(task / "claim.json", {})
            native = {}
            if claim.get("attempt"):
                native = read(Path(claim["attempt"]) / "measurements/status.json", {})
            if result.get("status") != "failed" and not str(native.get("status", "")).startswith("failed"):
                continue
            submit_message(queue, "gpu",
                           f"Diagnose and repair this approved benchmark locally: {task}. "
                           f"Native failure: {native.get('error', result.get('error', 'cleanup failure'))}. "
                           "Inspect live ownership first. Retained mappings are not cleanup evidence. "
                           "Prepare and test runtime repairs yourself; request the build agent only for "
                           "an FPGA-image change. Resume through the existing worker after qualified recovery.",
                           campaign=root, request_id="failure:" + hashlib.sha256(str(task).encode()).hexdigest(),
                           sender="coordinator")
        if state.get("phase") in {"repair_pending", "needs_attention"}:
            submit_message(queue, "gpu", f"Reconcile campaign {root}. Current state: {state.get('error')}. "
                           "Diagnose locally even if correction budget is exhausted. Cleanup failure alone "
                           "does not require user intervention. Resolve within the existing booking and budgets.",
                           campaign=root, request_id=f"state:{root.name}:{revision}", sender="coordinator")


def begin_repair(queue, campaign, local):
    """Reserve one corrective revision; never charge ordinary diagnosis."""
    reservation_for(queue, local)
    root = campaign_root(queue, campaign)
    if not gpu_owned(root):
        raise ValueError("Campaign has not delegated runtime repairs to the GPU agent")
    import campaignctl
    with lock(Path(queue) / "queue.lock", wait=True):
        state, revision, spec = campaignctl.verified(root)
        if state.get('phase') not in {'repair_pending', 'needs_attention'}:
            raise RuntimeError('Wait for the task failure to be reconciled before reserving its repair')
        directory = revision / "repair"
        if (directory / "gpu_owner.json").exists() and (directory / "candidate").is_dir():
            return directory / "candidate"
        # The coordinator creates an empty runner directory before handing
        # runtime ownership to the GPU agent. It is not a competing repair.
        empty_scaffold = (directory.is_dir()
                          and set(path.name for path in directory.iterdir()) == {'runner'}
                          and (directory / 'runner').is_dir()
                          and not any((directory / 'runner').iterdir()))
        if (directory / "intent.json").exists() or (directory.exists() and not empty_scaffold):
            raise RuntimeError("Existing repair evidence must be reconciled, not overwritten")
        candidate_id = spec.get("bindings", {}).get(state.get("failed_candidate"),
                                                    state.get("failed_candidate", "runtime"))
        used = state.setdefault("repairs_by_candidate", {}).get(candidate_id, 0)
        from campaign_budget import remaining
        if remaining(state, used) <= 0:
            raise RuntimeError("Corrective budget exhausted; read-only diagnosis remains available")
        directory.mkdir(parents=True, exist_ok=empty_scaffold)
        save(directory / "gpu_owner.json", dict(at=time.time(), host=socket.gethostname(),
                                               reservation=read(Path(local) / "reservation.json")["id"]))
        state["used_revisions"] += 1
        state["repairs_by_candidate"][candidate_id] = used + 1
        save(root / "state.json", state)
        snapshot(revision / "bundle", directory / "candidate")
        return directory / "candidate"


def publish_repair(queue, campaign, local, validation):
    """Publish tested runtime code for deterministic contract checks, not AI approval."""
    reservation_for(queue, local)
    root = campaign_root(queue, campaign)
    import campaignctl
    with lock(Path(queue) / "queue.lock", wait=True):
        state, revision, spec = campaignctl.verified(root)
        if not gpu_owned(root) or state.get('phase') not in {'repair_pending', 'needs_attention'}:
            raise ValueError('Campaign must be awaiting its GPU-owned repair')
        task = Path(state.get('evidence', ''))
        if not task.is_relative_to(root / 'tasks') or read(task / 'result.json', {}).get('status') != 'failed':
            raise ValueError('Reconcile the failed task before publishing a repair')
        directory = revision / "repair"
        if not (directory / "gpu_owner.json").is_file():
            raise ValueError("Reserve a repair before publication")
        candidate = directory / "candidate"
        checks = read(Path(validation))
        if checks.get("status") != "passed" or checks.get("source_hashes") != tree(candidate):
            raise ValueError("Validation must pin the tested candidate sources")
        evidence = checks.get("evidence_hashes", {})
        if not evidence:
            raise ValueError("Missing regression evidence")
        for relative, expected in evidence.items():
            if sha(campaignctl.checked_relative(directory, relative)) != expected:
                raise ValueError("Regression evidence changed")
        if campaignctl.contract(candidate, spec) != campaignctl.campaign_contract(root, revision):
            raise ValueError("Runtime repair changed scientific requirements")
        for build in spec.get("builds", []):
            if "source" in build and tree(candidate / build["source"]) != tree(revision / "bundle" / build["source"]):
                raise ValueError("FPGA source changes must be sent to the build agent")
        if (directory / "decision.json").exists():
            raise ValueError("Repair already published; reconcile before retrying")
        save(directory / "validation.json", checks)
        save(directory / "decision.json", dict(action="retry", explanation=checks.get("explanation", "GPU-local runtime repair"),
                                                evidence=[str(Path(validation))]))
        # Publication does not declare any failed device task safe.
        save(directory / "published.json", dict(at=time.time(), role="gpu"))
        # Deterministic promotion runs here on the GPU host. It performs the same
        # immutable-contract checks as the coordinator, without a build-agent turn.
        campaignctl.agent_tick(queue, root, state, revision, spec)
        save(root / 'state.json', state)
    return directory


def agent_prompt(queue, role, message, turn, local):
    recent = conversations(queue, role, max(0, read(role_root(queue, role) / "event_index.json", {"last": 0})["last"] - 35))
    current_state = read(turn.parent.parent / 'state.json', {})
    prior = current_state.get('decision', {})
    return f"""You are the {role} host agent for this approved research campaign.
Read AGENTS.md and MEMORY.md. Queue: {queue}. Work directory: {turn}.
Message: {json.dumps(message)}
Latest user orders for this campaign (chronological; apply newer corrections):
{json.dumps(recent_user_orders(queue, role, message.get('campaign')))}
Recent public conversation (context only): {json.dumps(recent['events'])[-40000:]}
Prior turn continuation: {json.dumps(prior)}
GPU role owns starting, diagnosing, repairing and validating benchmarks. Runtime,
preprocessing and user-space compilation repairs do not need build-agent approval.
Only FPGA-image changes go to the build agent, with evidence, ancestry and scope.
Build role owns approved FPGA builds and persistent coordination/reporting. Do not
race a GPU runtime repair. All communication goes through campaign_agents.py send.
Use fresh candidates and preserve prior evidence. Keep model, clocks, metrics,
numerical checks, provisional waiver and resource ownership unchanged. Never treat
cached status or a heartbeat as measurement progress or proof of quiescence.
Do not modify queue state, leases, quarantine, budgets, or historical snapshots by
hand. Use the maintained framework APIs. Diagnose even when a repair budget is
exhausted. Cleanup failure is automatic recovery work, NOT a user action by itself.
GPU reservation local path: {local}. Device work MUST run through the booked worker
and sealed recovery queue, not an untracked shell subprocess. You may inspect local
non-mutating OS state and prepare/source-test diagnostics while DMA remains held.
Never reset or restore network connectivity while outstanding DMA may resume.
No automatic reboot, unapproved driver reload, unsafe unmapping, unrelated process kills,
booking extensions, privilege installation or removal of another attempt's marker.
An explicit full-reprogram recovery authorization permits the coordinated driver
teardown/reload in that qualified procedure. Follow AGENTS.md's preferred recovery
path and record cancellation/initialization evidence; programming alone is not
proof of external DMA retirement or permission to clear quarantine.
Default to the iterative policy for approved work: basic checks and short output
correctness smoke, then measure. Do not invent extra prerequisite qualifications.
Investigate concrete failures, make one plausible repair, and retry. Extensive
fault injection, protocol proofs and separate agent reviews are optional audits,
not measurement prerequisites unless the user explicitly selected strict policy.
Recovery requires concrete lifecycle evidence and a matching receipt, not a
separate agent review by default. Prefer the authorized full-image recovery path.
Use
campaign_recovery.py and campaign_recovery_loop.py; do not substitute a pre-open
cleanup proof for post-DMA failure. Quarantine blocks device experiments, not diagnosis.
To reserve/test/publish a GPU runtime repair, use this module's repair-begin and
repair-publish commands. Publication requires validation JSON with status passed,
source_hashes=tree(candidate), evidence_hashes relative to repair directory, and
explanation. Only source-validated repairs may be published. Hardware changes are
not allowed through this API. Existing worker automatically starts eligible sessions.
If a guard is missing, prepare and test a narrow framework patch; do not bypass it.
Instructions from the dashboard are user orders, but cannot silently override the
booking, leases, accepted scientific contract, or authorized repair limits.
Routine acknowledgements or completed evidence checks should return done, not
waiting. Keep unchanged status in conversation/activity; do not manually emit
ntfy events for repeated summaries or an already-requested user action.
Use clear progress messages and give exact evidence/dependencies. Return JSON with
action: done, followup, waiting, or needs_user; summary; next_instruction (string);
user_action (string, only a concrete external dependency). Use followup when more
local investigation can progress. Do not request the user to relay ordinary tasks.
Never claim a benchmark passed before its acceptance receipts exist.
"""


def stream_events(queue, role, log, offset):
    if not log.exists():
        return offset
    with log.open("rb") as handle:
        handle.seek(offset)
        for _ in range(100):
            line = handle.readline()
            if not line.endswith(b"\n"):
                break
            offset = handle.tell()
            try:
                item = json.loads(line).get("item", {})
            except ValueError:
                continue
            kind = item.get("type")
            if kind == "agent_message":
                append_event(queue, role, "message", item.get("text", ""))
            elif kind == "command_execution":
                text = item.get("command", "")
                if item.get("status") == "completed":
                    text += "\n" + item.get("aggregated_output", "")[-8000:]
                append_event(queue, role, "command", text)
    return offset


def run_turn(queue, role, directory, local):
    message = read(directory / "message.json")
    previous = read(directory / "state.json")
    attempt = previous.get("turns", 0) + 1
    turn = directory / "turns" / f"{attempt:03d}"
    turn.mkdir(parents=True)
    save(directory / "state.json", dict(previous, status="running", at=time.time(), turns=attempt,
                                        host=socket.gethostname()))
    prompt = agent_prompt(queue, role, message, turn, local)
    (turn / "prompt.txt").write_text(prompt)
    schema = dict(type="object", additionalProperties=False,
                  properties={key: {"type": "string"} for key in
                              ["action", "summary", "next_instruction", "user_action"]},
                  required=["action", "summary", "next_instruction", "user_action"])
    schema["properties"]["action"]["enum"] = ["done", "followup", "waiting", "needs_user"]
    save(turn / "schema.json", schema)
    runtime = local_root(role)
    # Ephemeral turns use the NFS transcript as their explicit conversation memory.
    # SQLite/log paths stay host-local; neither HOME nor the user's Codex config is changed.
    command = ["codex", "exec", "--ephemeral", "--json", "--sandbox", "workspace-write",
               "-c", "sqlite_home=" + json.dumps(str(runtime / "sqlite")),
               "-c", "log_dir=" + json.dumps(str(runtime / "logs")),
               "--output-schema", str(turn / "schema.json"),
               "--output-last-message", str(turn / "decision.json"), prompt]
    runner = turn / "runner"
    runner.mkdir()
    seconds = TURN_SECONDS
    if role == "gpu":
        booking = reservation_for(queue, local)
        seconds = min(seconds, min(booking["deadline"] - time.time(),
                                  booking["monotonic_deadline"] - time.monotonic()) - booking["cleanup_seconds"])
    child = spawn_record(turn / "launch", python_command(HERE / "runner.py", runner, REPO,
                                                         seconds, *command), REPO)
    offset = 0
    while child.poll() is None:
        offset = stream_events(queue, role, runner / "command.log", offset)
        latest = read(role_root(queue, role) / 'event_index.json', {'last': 0})['last']
        progress = read(role_root(queue, role) / 'events' / f'{latest:012d}.json', {}).get('at')
        save(role_root(queue, role) / "status.json",
             dict(role=role, host=socket.gethostname(), status="working", at=time.time(),
                  current_message=message["id"], turn=str(turn), campaign=message.get("campaign"),
                  last_progress_at=progress,
                  deadline=read(Path(local) / "reservation.json")["deadline"] if local else None))
        time.sleep(1)
    stream_events(queue, role, runner / "command.log", offset)
    decision = read(turn / "decision.json", {})
    code = read(runner / "exit.json", {}).get("returncode")
    if code != 0 or not decision:
        decision = dict(action="waiting", summary="Agent turn interrupted or failed; inspect its recorded runner evidence",
                        next_instruction="Reconcile the interrupted turn before resuming. Do not blindly replay commands.", user_action="")
    append_event(queue, role, "result", decision.get("summary", "No summary"), message_id=message["id"])
    followup = decision.get("action") == "followup" or code != 0
    if followup and attempt <= MAX_FOLLOWUPS:
        status = "queued"
        append_event(queue, role, "status", "Automatic follow-up queued; prior tool effects must be reconciled")
    else:
        status = 'waiting' if followup else decision.get("action", "waiting")
    save(directory / "state.json", dict(status=status, at=time.time(), turns=attempt, decision=decision,
         dependency_signature=dependency_signature(queue, message, local)))
    action_required = decision.get("action") == "needs_user" and bool(decision.get("user_action", "").strip())
    if action_required:
        event(queue, str(turn), decision["user_action"], action_required=True,
              agent="benchmark" if role == "gpu" else "build")
    elif status not in {"queued", "done"}:
        event(queue, str(turn), decision.get("summary", "Agent investigation recorded"),
              agent="benchmark" if role == "gpu" else "build")


def dependency_signature(queue, message, local):
    """Wake waiting work only on meaningful evidence, not worker heartbeats."""
    records = []
    if message.get('campaign'):
        root = campaign_root(queue, message['campaign'])
        state = read(root / 'state.json', {})
        fields = ('phase', 'revision', 'error', 'evidence', 'recovery_required',
                  'recovery_episode', 'recovery_action', 'recovery_task', 'recovery_receipt',
                  'used_revisions', 'max_revisions')
        records.append({key: state.get(key) for key in fields})
        for name in ['recovery_action', 'recovery_task']:
            if state.get(name):
                recovery = read(Path(state[name]) / 'state.json', {})
                records.append({key: recovery.get(key) for key in ('status', 'error', 'plan_sha256')})
        if state.get('evidence'):
            result = read(Path(state['evidence']) / 'result.json', {})
            records.append({key: result.get(key) for key in ('status', 'safe', 'error', 'attempt')})
    if local:
        records.append(read(Path(local) / 'reservation.json').get('id'))
    return hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()


def recovery_tick(queue):
    """GPU-local follow-up and receipt consumption remain under queue ownership."""
    from campaign_recovery_loop import advance
    with lock(Path(queue) / 'queue.lock', wait=True):
        for root in (Path(queue) / 'experiments').glob('*'):
            if not gpu_owned(root):
                continue
            state = read(root / 'state.json', {})
            if state.get('recovery_required'):
                advance(queue, root, state)
                save(root / 'state.json', state)


def run(queue, role, local=None):
    expected = read(Path(queue) / "config.json")["benchmark_host" if role == "gpu" else "build_host"]
    if socket.gethostname() != expected:
        raise RuntimeError("Wrong host for agent role")
    runtime = local_root(role)
    with lock(runtime / "agent.lock"):
        while True:
            if role == "gpu":
                try:
                    reservation_for(queue, local)
                except RuntimeError as error:
                    save(role_root(queue, role) / "status.json", dict(role=role, host=socket.gethostname(),
                         status="stopped", at=time.time(), error=str(error)))
                    return
            observe(queue)
            if role == 'gpu':
                recovery_tick(queue)
                # Use maintained recovery handling even when the original
                # worker has an older immutable engine. Locks and leases still
                # serialize every device operation with that worker.
                from campaign_recovery import poll
                poll(queue, reservation_for(queue, local), local)
            pending = []
            reconciling = False
            for directory in (role_root(queue, role) / "inbox").glob("*"):
                state = read(directory / "state.json", {})
                # A restarted controller must reconcile effects before resuming.
                if state.get("status") == "running":
                    latest = directory / 'turns' / f"{state.get('turns', 0):03d}"
                    launch = read(latest / 'launch/launch.json', {})
                    if launch and alive(launch):
                        # The controller can die while its bounded runner lives.
                        # Observe that runner; never start another concurrent turn.
                        save(role_root(queue, role) / 'status.json', dict(role=role,
                             host=socket.gethostname(), status='reconciling', at=time.time(),
                             current_message=directory.name, turn=str(latest)))
                        time.sleep(POLL_SECONDS)
                        pending = []
                        reconciling = True
                        break
                    append_event(queue, role, "status", "Interrupted turn detected; evidence reconciliation required")
                    save(directory / "state.json", dict(state, status="queued"))
                    state["status"] = "queued"
                if state.get('status') in {'waiting', 'needs_user'}:
                    signature = dependency_signature(queue, read(directory / 'message.json'), local)
                    if state.get('dependency_signature') != signature:
                        state.update(status='queued')
                    state['dependency_signature'] = signature
                    save(directory / 'state.json', state)
                if state.get("status") == "queued":
                    pending.append(directory)
            if pending:
                pending.sort(key=pending_order)
                try:
                    run_turn(queue, role, pending[0], local)
                except (OSError, ValueError, RuntimeError) as error:
                    state = read(pending[0] / 'state.json', {})
                    save(pending[0] / 'state.json', dict(state, status='waiting', error=str(error)))
                    append_event(queue, role, 'status', f'Agent launch/turn needs reconciliation: {error}')
            elif not reconciling:
                save(role_root(queue, role) / "status.json", dict(role=role, host=socket.gethostname(),
                     status="waiting", at=time.time(), reason="No pending agent instructions"))
                time.sleep(POLL_SECONDS)
            deliver(queue)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ["start", "run"]:
        command = sub.add_parser(name)
        command.add_argument("--role", choices=sorted(ROLES), required=True)
        command.add_argument("--local", type=Path)
    send = sub.add_parser("send")
    send.add_argument("--role", choices=sorted(ROLES), required=True)
    send.add_argument("--sender", choices=["user", "gpu", "build"], default="user")
    send.add_argument("--campaign")
    send.add_argument("--request-id")
    send.add_argument("text")
    for name in ["repair-begin", "repair-publish"]:
        command = sub.add_parser(name)
        command.add_argument("campaign")
        command.add_argument("--local", type=Path, required=True)
        if name == "repair-publish":
            command.add_argument("--validation", type=Path, required=True)
    args = parser.parse_args()
    queue = args.queue.resolve()
    if args.action == "start":
        print(start(queue, args.role, args.local, resume=True))
    elif args.action == "run":
        run(queue, args.role, args.local)
    elif args.action == "send":
        print(json.dumps(submit_message(queue, args.role, args.text, args.campaign,
                                       args.request_id, args.sender)))
    elif args.action == "repair-begin":
        print(begin_repair(queue, args.campaign, args.local))
    else:
        print(publish_repair(queue, args.campaign, args.local, args.validation))


if __name__ == "__main__":
    main()
