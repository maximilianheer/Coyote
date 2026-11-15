"""Acquire the existing shared permit before starting a fresh build controller."""

import fcntl
import json
import os
from pathlib import Path
import sys
import time

import buildctl


def main(campaign, permits):
    # Keep the permit in this process for the controller's entire lifetime.
    # Existing build adapters may take a nested permit; redirect that inner
    # lock to a private lock while this outer lock accounts for shared capacity.
    handles = []
    while not handles:
        config = json.loads((permits / 'capacity.json').read_text())
        if config.get('policy') != 'shared' or not 1 <= config['slots'] <= 6:
            raise ValueError('Expected shared capacity of at most six builds')
        for slot in range(config['slots']):
            handle = (permits / f'slot_{slot}.lock').open('a+')
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                continue
            handle.seek(0)
            handle.truncate()
            json.dump(dict(pid=os.getpid(), campaign=str(campaign), at=time.time()), handle)
            handle.flush()
            handles.append(handle)
            break
        if not handles:
            time.sleep(2)
    os.environ.pop('HLS4ML_IMPLEMENTATION_PERMITS', None)
    os.environ['HLS4ML_IMPLEMENTATION_LOCK'] = str(campaign / 'nested_implementation.lock')
    try:
        buildctl.run(campaign)
    finally:
        for handle in handles:
            handle.close()


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]))
