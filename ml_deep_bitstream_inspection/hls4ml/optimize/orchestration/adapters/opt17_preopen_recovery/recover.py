"""Narrow recovery for the recorded ABI7 wrong-device open failure.

No reset, driver operation, DMA submission, GPU access or process signal occurs.
The only device operation is a read-only mapping of the user CSR aperture, using
the pinned Coyote ABI. Ownership retirement requires pristine, idle FPGA state.
"""
import fcntl
import hashlib
import json
import mmap
import os
from pathlib import Path
import socket
import struct
import sys
import time

EXPECTED_IMAGE = 'bc117a2c0afa8beac9c429584c97047c91c43a787ec0137cb23d0302ccbe199f'
EXPECTED_DRIVER = '73801025edabbe874b835c1cdcfb8eeeafc6a6a136e5637595341278a8731f09'
EXPECTED_ERROR = "RuntimeError('ERROR: cThread instance could not be obtained, vfid: 0')"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read(path):
    return json.loads(Path(path).read_text())


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def save(path, value):
    path = Path(path)
    temporary = path.with_suffix('.tmp')
    with temporary.open('w') as handle:
        json.dump(value, handle, indent=2)
        handle.write('\n')
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def pristine(samples):
    require(len(samples) == 3 and all(len(row) == 64 for row in samples), 'Three complete CSR samples required')
    zero = [0, 1, 2, 3, 6, 7, 8, 9, 10, 11, 14, *range(16, 40), *range(48, 64)]
    for row in samples:
        require(row[4] == 0x4342595400070011, 'Wrong FPGA ABI or variant')
        require(all(row[index] == 0 for index in zero), 'FPGA is not pristine and unarmed; recovery refused')
        require(row[12] == 7500000000 and row[13] == 250 and row[15] == 4,
                'FPGA configuration differs from reset defaults')
    require(samples[0][5] < samples[1][5] < samples[2][5], 'FPGA clock is not advancing')


def process_record(pid, proc_root):
    try:
        fields = (proc_root / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()
    except FileNotFoundError:
        return None
    return dict(pid=int(pid), state=fields[0], parent=int(fields[1]),
                group=int(fields[2]), session=int(fields[3]), start_ticks=fields[19])


def verify_retired(request, proc_root=Path('/proc')):
    """Verify recorded ownership, without reading unrelated process environments.

    This is valid only alongside the pinned pre-open failure and pristine CSR
    checks below. It is not a general substitute for draining an armed device.
    """
    old = request['reservation']
    local = Path(old['local'])
    recorded = read(local / 'reservation.json')
    require(all(recorded[key] == old[key] for key in ['id', 'token', 'host', 'local']),
            'Old watchdog reservation identity mismatch')
    terminal = read(local / 'terminal.json')
    require(terminal.get('status') in ['deadline', 'exited']
            and isinstance(terminal.get('forced'), bool), 'Missing watchdog termination evidence')
    attempt = Path(request['attempt'])
    require(terminal.get('at', 0) >= read(attempt / 'session_budget.json')['started_at'],
            'Watchdog termination predates this attempt')
    identity_paths = [local / 'supervisor.json', attempt / 'identity.json',
                      *[attempt / stage / 'identity.json' for stage in
                        ['00_preflight', '01_setup', '02_admit', '03_cleanup']]]
    boot_id = (proc_root / 'sys/kernel/random/boot_id').read_text().strip()
    records = []
    groups = set()
    for path in identity_paths:
        record = read(path)
        require(record.get('boot_id') == boot_id, 'Host rebooted; this recovery does not qualify a new boot')
        pid = int(record['pid'])
        observed = process_record(pid, proc_root)
        require(not observed or observed['state'] == 'Z'
                or observed['start_ticks'] != record['start_ticks'],
                'An original benchmark/watchdog process is still alive')
        records.append(dict(path=str(path), expected=record, observed=observed))
        # Stage runners and the guardian started their own sessions. An orphan
        # retains that session/group even after its parent disappears.
        groups.add(pid)
    for pid in terminal.get('pids', []):
        observed = process_record(int(pid), proc_root)
        require(not observed or observed['state'] == 'Z',
                'A terminal-watchdog PID remains live; reconcile its identity')
    for path in proc_root.glob('[0-9]*'):
        observed = process_record(int(path.name), proc_root)
        if not observed or observed['state'] == 'Z':
            continue
        require(observed['group'] not in groups and observed['session'] not in groups,
                'An orphan remains in an original benchmark process group/session')
    return dict(scope='recorded watchdog and benchmark identities plus orphan groups',
                terminal=terminal, identities=records, boot_id=boot_id)


def main(request_path):
    request = read(request_path)
    attempt = Path(request['attempt'])
    run = Path(request['run'])
    source = run / 'snapshot/adapter/opt17'
    output = Path(request['output'])
    require(socket.gethostname() == request['reservation']['host'] == 'hacc-gpu-u55c-01.inf.ethz.ch',
            'Wrong recovery host')
    require(time.time() + 60 < request['reservation_deadline'], 'Booking nearly expired')
    require(bool(os.environ.get('COYOTE_BENCH_OWNER')), 'Recovery must run under a booked supervisor')
    failure = read(attempt / 'changing_inputs/status.json')
    require(failure.get('status') == 'failed_holding_mappings' and failure.get('error') == EXPECTED_ERROR,
            'Recovery is restricted to the recorded device-open failure')
    for name in ['queued.json', 'trials.json', 'trial_journal.jsonl', 'runtime.json']:
        require(not (attempt / 'changing_inputs' / name).exists(), 'Evidence of postinitialization work exists')
    installed = read(attempt / 'programming/installed_image.json')
    require(installed['sha256'] == request['variant']['image']['sha256'] == EXPECTED_IMAGE,
            'Wrong accepted image')
    require(installed['driver_sha256'] == EXPECTED_DRIVER and digest(installed['driver']) == EXPECTED_DRIVER,
            'Driver identity changed')
    compile_record = read(attempt / 'compile_receipt.json')
    require(compile_record['status'] == 'passed', 'Missing compiler identity')
    for relative, expected in compile_record['sources'].items():
        require(digest(source / relative) == expected, 'Compiled native source changed: ' + relative)
    for relative, expected in compile_record['binaries'].items():
        require(digest(attempt / 'native_build' / relative) == expected, 'Native binary changed: ' + relative)
    # Bind the exception interpretation to the exact inspected Python/C++ source
    # hashes, not merely an error string that another implementation could reuse.
    qualification = read(Path(__file__).with_name('qualification.json'))
    for relative, expected in qualification['sources'].items():
        require(digest(source / relative) == expected, 'Open-failure source qualification changed')
    bdf = request['environment']['device']['bdf']
    require(bdf == installed['bdf'] == '0000:81:00.0', 'Target BDF changed')
    driver = Path('/sys/bus/pci/drivers/coyote_driver')
    bound = sorted(p.name for p in driver.glob('????:??:??.?') if p.is_symlink())
    require(bound == [bdf], 'Coyote PCI device enumeration is ambiguous')
    nodes = sorted(str(p) for p in Path('/dev').glob('coyote_fpga_*_v0'))
    require(nodes == ['/dev/coyote_fpga_0_v0'], 'Expected unique driver index0; refuse guessing')
    require(not Path('/dev/coyote_fpga_2_v0').exists(), 'Failing device node now exists; diagnosis is not applicable')
    for stage in ['00_preflight', '01_setup']:
        require(read(attempt / stage / 'exit.json').get('returncode') == 0,
                'Preflight/programming did not complete normally')
    statuses = {str(path.relative_to(attempt)) for path in attempt.glob('*/status.json')}
    require(statuses == {'changing_inputs/status.json'},
            'Unexpected native work exists; pre-open-only recovery refused')
    require(read(attempt / 'gpu_only/gpu_gate.json').get('status') == 'passed',
            'Earlier GPU-only gate did not pass before normal preflight exit')
    observed = verify_retired(request)
    generation_path = Path(request['variant']['settings']['generation_state'])
    previous = read(generation_path)
    require(previous == qualification['expected_generation_state'],
            'Generation no longer matches the qualified failed attempt')
    require(previous.get('active') is True and previous.get('owner') == request['reservation']['token'],
            'Generation belongs to another owner or was already retired')
    # MMAP_CTRL=3 pages and CTRL_REGION_SIZE=64KiB are pinned by cDefs.hpp.
    # This does not issue IOCTL_REGISTER_CTID, clear counters, or write any CSR.
    require(mmap.PAGESIZE == 4096, 'Unexpected Coyote page size')
    module = Path('/sys/module/coyote_driver')
    require(int((module / 'refcnt').read_text()) == 0 and not list((module / 'holders').iterdir()),
            'Coyote module still has live references; do not open or close the device')
    fd = os.open(nodes[0], os.O_RDWR | os.O_SYNC)
    try:
        with mmap.mmap(fd, 65536, flags=mmap.MAP_SHARED, prot=mmap.PROT_READ, offset=3 * mmap.PAGESIZE) as region:
            samples = []
            for _ in range(3):
                samples.append([struct.unpack_from('<Q', region, index * 8)[0] for index in range(64)])
                time.sleep(0.02)
            save(output.with_name('csr_observations.json'), dict(samples=samples, at=time.time()))
            pristine(samples)
    finally:
        os.close(fd)
    require(int((module / 'refcnt').read_text()) == 0, 'Coyote reference remains after CSR observation')
    verify_retired(request)
    evidence = output.with_name('preopen_evidence.json')
    save(evidence, dict(status='passed', scope='wrong-device open before arm', attempt=str(attempt),
                        samples=samples, inspected_processes=observed, nodes=nodes, bdf=bdf,
                        image_sha256=EXPECTED_IMAGE, driver_sha256=EXPECTED_DRIVER,
                        original_generation=previous, at=time.time()))
    with generation_path.with_suffix('.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        require(read(generation_path) == previous, 'Generation changed during recovery')
        save(generation_path, dict(previous, active=False, retired_at=time.time(),
                                   external_recovery=dict(evidence=str(evidence), sha256=digest(evidence))))
    save(output, dict(status='passed', safe=True, attempt=str(attempt), device_quiescent=True,
                      original_ownership_retired=True, evidence=[str(evidence)],
                      scope='Pristine FPGA, failed open, no remaining owner; no reset or DMA performed'))


if __name__ == '__main__':
    main(Path(sys.argv[1]))
