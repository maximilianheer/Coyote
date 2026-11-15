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
import pwd
import shlex
import socket
import stat
import struct
import subprocess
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


def inspect_processes(old_token, target_uid=None):
    if target_uid is None:
        target_uid = os.getuid()
    expected = ('COYOTE_BENCH_OWNER=' + old_token).encode()
    observed = []
    for process in Path('/proc').glob('[0-9]*'):
        try:
            if process.stat().st_uid != target_uid:
                continue
            status = (process / 'stat').read_text().rsplit(')', 1)[1].split()[0]
            if status == 'Z':
                continue
            require(expected not in (process / 'environ').read_bytes().split(b'\0'),
                    'An original reservation process remains alive')
            handles = []
            for fd in (process / 'fd').iterdir():
                try:
                    target = os.readlink(fd)
                except FileNotFoundError:
                    continue
                require('/dev/coyote' not in target, 'Another process has a Coyote device open')
                handles.append(target)
            maps = (process / 'maps').read_text()
            require('/dev/coyote' not in maps, 'Another process retains a Coyote mapping')
            observed.append(int(process.name))
        except FileNotFoundError:
            continue
    return observed


def inspector_command(old_token):
    helper = Path('/usr/local/sbin/coyote-bench-process-inspect')
    pinned_helper = Path(__file__).with_name('coyote-bench-process-inspect')
    require(helper.exists() and pinned_helper.exists(),
            'An administrator must run bench install-inspector on the GPU host')
    metadata = helper.lstat()
    require(stat.S_ISREG(metadata.st_mode) and metadata.st_uid == 0
            and not metadata.st_mode & 0o022,
            'Process inspector must be a root-owned, non-writable regular file')
    require(digest(helper) == digest(pinned_helper), 'Installed process inspector identity differs from qualified source')
    return ['sudo', '-n', str(helper), old_token]


def checked_process_inspection(request_path, old_token):
    try:
        return inspect_processes(old_token)
    except PermissionError:
        # A same-UID non-dumpable process can hide /proc metadata. Do not silently
        # skip it. The existing host sudo/PTY facility runs only this read-only
        # mode; device access and generation retirement remain unprivileged.
        command = inspector_command(old_token)
        completed = subprocess.run(
            ['/usr/bin/script', '--quiet', '--return', '--command', shlex.join(command), '/dev/null'],
            text=True, capture_output=True, timeout=30, check=False)
        if completed.returncode:
            # Preserve the actual policy/inspection failure for the coordinator.
            # A wrapper exit code alone is not sufficient to diagnose recovery.
            print(completed.stdout, file=sys.stderr)
            print(completed.stderr, file=sys.stderr)
            completed.check_returncode()
        lines = [line.strip().split('=', 1)[1] for line in completed.stdout.splitlines()
                 if line.strip().startswith('COYOTE_PROCESS_INSPECTION=')]
        require(len(lines) == 1, 'Missing privileged process-inspection receipt')
        record = json.loads(lines[0])
        require(record.get('status') == 'passed' and record.get('uid') == os.getuid()
                and record.get('scope') == 'read_only_proc', 'Invalid process-inspection receipt')
        return record['pids']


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
    observed = checked_process_inspection(request_path, request['reservation']['token'])
    generation_path = Path(request['variant']['settings']['generation_state'])
    previous = read(generation_path)
    require(previous.get('active') is True and previous.get('owner') == request['reservation']['token'],
            'Generation belongs to another owner or was already retired')
    # MMAP_CTRL=3 pages and CTRL_REGION_SIZE=64KiB are pinned by cDefs.hpp.
    # This does not issue IOCTL_REGISTER_CTID, clear counters, or write any CSR.
    require(mmap.PAGESIZE == 4096, 'Unexpected Coyote page size')
    fd = os.open(nodes[0], os.O_RDWR | os.O_SYNC)
    try:
        with mmap.mmap(fd, 65536, flags=mmap.MAP_SHARED, prot=mmap.PROT_READ, offset=3 * mmap.PAGESIZE) as region:
            samples = []
            for _ in range(3):
                samples.append([struct.unpack_from('<Q', region, index * 8)[0] for index in range(64)])
                time.sleep(0.02)
            pristine(samples)
    finally:
        os.close(fd)
    checked_process_inspection(request_path, request['reservation']['token'])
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
    if sys.argv[1] == '--inspect-processes':
        request = read(sys.argv[2])
        target_uid = int(sys.argv[3])
        require(os.geteuid() == 0, 'Inspection fallback requires privilege')
        require(target_uid == pwd.getpwnam('sdeheredia').pw_uid,
                'Inspection is restricted to the benchmark owner')
        require(socket.gethostname() == request['reservation']['host'], 'Wrong inspection host')
        pids = inspect_processes(request['reservation']['token'], target_uid)
        print('COYOTE_PROCESS_INSPECTION=' + json.dumps(
            dict(status='passed', scope='read_only_proc', uid=target_uid, pids=pids)))
    else:
        main(Path(sys.argv[1]))
