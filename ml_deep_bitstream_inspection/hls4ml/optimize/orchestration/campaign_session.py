"""Reservation-aware wrapper around an immutable benchctl session guardian."""

from contextlib import ExitStack
import os
from pathlib import Path
import sys


def main(run, attempt, variant_id, round_id):
    sys.path.insert(0, str(run / 'snapshot/engine'))
    import bench_session
    from bench_common import lock, read, verify
    from runner import save

    spec = verify(run, host=True)
    variant = next(item for item in spec['variants'] if item['id'] == variant_id)
    original_stage = bench_session.stage

    def stage(*args, **kwargs):
        name = args[5]
        stop = os.environ.get('COYOTE_BENCH_STOP')
        task = os.environ.get('COYOTE_BENCH_TASK')
        stopping = (stop and Path(stop).exists()) or (task and (Path(task) / 'STOP').exists())
        if name != 'cleanup' and stopping:
            raise InterruptedError('Task or reservation cleanup requested')
        return original_stage(*args, **kwargs)

    bench_session.stage = stage
    markers = []
    with ExitStack() as leases:
        for value in sorted(variant['settings'].get('resource_leases', [])):
            path = Path(value)
            leases.enter_context(lock(path))
            marker = Path(str(path) + '.bench-unsafe.json')
            if marker.exists():
                raise RuntimeError('Resource quarantined: ' + str(marker))
            save(marker, dict(run=str(run), attempt=str(attempt), reason='Session owns resource until safe cleanup'))
            markers.append(marker)
        bench_session.execute(run, attempt, variant_id, round_id)
        result = read(attempt / 'status.json')
        if result.get('safe'):
            for marker in markers:
                marker.unlink()


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
