#!/usr/bin/env python3
"""Physical NIC-to-Coyote WRITE admission, with poisoned HBM readback."""
import argparse
import json
import os
from pathlib import Path
import time

import numpy as np
from net_transport import Transport


def network_snapshot():
    result = {}
    for path in Path('/sys/kernel/coyote_sysfs_0').glob('cyt_attr_*'):
        if path.name in ['cyt_attr_nstats', 'cyt_attr_cnfg', 'cyt_attr_ip', 'cyt_attr_mac']:
            result[path.name] = path.read_text()
    for name in ['tx_bytes', 'rx_bytes', 'tx_packets', 'rx_packets', 'tx_errors', 'rx_errors']:
        result['nic_' + name] = (Path('/sys/class/net/data1/statistics') / name).read_text().strip()
    return result


def run(args):
    args.output.mkdir(parents=True, exist_ok=False)
    os.sched_setaffinity(0, {64})
    (args.output / 'network_before.json').write_text(json.dumps(network_snapshot(), indent=2))
    transport = Transport(134217728, 0)
    (args.output / 'endpoint.json').write_text(json.dumps(dict(transport.endpoint()), indent=2))
    print(json.dumps(dict(transport.endpoint())), flush=True)
    lengths = [64] if args.smoke else [1, 63, 64, 65, 4096, 4097, 65535, 65536, 65537,
                                      1048576, 4194304, 16777216, 67108864, 134217664]
    count = 0
    try:
        with (args.output / 'transfers.jsonl').open('w', buffering=1) as output:
            for window in ([1] if args.smoke else [1, 4]):
                transport.set_window(window)
                for length in lengths:
                    index = np.arange(length, dtype=np.uint64)
                    raw = ((index * 131) ^ (index >> 9) ^ ((count + 1) * 37)).astype(np.uint8)
                    transport.load(raw)
                    transport.start(count + 1)
                    row = dict(transport.finish())
                    transport.verify(raw)
                    row.update(bytes=length, window=window, exact_hbm_readback=True, final_private_word_bytes=64,
                               wire_payload_bytes=row['diagnostic_payload_bytes'])
                    output.write(json.dumps(row) + '\n')
                    count += 1
                    print(json.dumps(dict(status='passed', bytes=length, window=window)), flush=True)
    except BaseException as error:
        status = dict(status='failed', error=repr(error), validated_transfers=count,
                      registers=dict(transport.snapshot()))
        (args.output / 'status.json').write_text(json.dumps(status, indent=2))
        raise
    finally:
        (args.output / 'network_after.json').write_text(json.dumps(network_snapshot(), indent=2))
    (args.output / 'status.json').write_text(json.dumps(dict(status='passed', validated_transfers=count), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--smoke', action='store_true')
    run(parser.parse_args())
