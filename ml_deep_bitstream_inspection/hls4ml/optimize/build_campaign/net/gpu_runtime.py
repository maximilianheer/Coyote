#!/usr/bin/env python3
"""HBM-resident ABI5 admission and latency collection; preload is untimed."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import struct
import shutil
import sys
import time

import numpy as np




REPO = Path(__file__).resolve().parents[4]
REFERENCE = REPO / 'hls4ml/optimize/runs/gpu_runtime_investigation_20261021_030038/hardware_xla_concrete'


def cases(path):
    result = []
    for line in path.read_text().splitlines():
        name, sweep, source, size, digest, logit = line.split('\t')
        result.append(dict(id=name, sweep=sweep, path=source, bytes=int(size),
                           sha256=digest, quantized_bits=int(logit, 16)))
    return result


def pixels(raw):
    if raw.size > 65536:
        selected = raw[np.arange(65536, dtype=np.int64) * (raw.size - 1) // 65535]
    else:
        selected = np.pad(raw, (0, 65536 - raw.size))
    return ((255 - selected).astype(np.float32) / np.float32(255)).reshape(1, 256, 256, 1)


class Gpu:
    def __init__(self):
        # Match the accepted R06 runtime and preserve its original source.
        os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'
        sys.path.insert(0, str(REFERENCE / 'software/gpu_runtime'))
        import tensorflow as tf
        from fp32_model import build_model
        from xla_runtime import CombinedInference
        tf.config.threading.set_inter_op_parallelism_threads(1)
        tf.config.threading.set_intra_op_parallelism_threads(1)
        for device in tf.config.list_physical_devices('GPU'):
            tf.config.experimental.set_memory_growth(device, True)
        tf.config.experimental.enable_tensor_float_32_execution(False)
        self.tf = tf
        self.infer = CombinedInference(build_model('/GPU:0'))
        self.cpu = build_model('/CPU:0')

    def prepare(self, raw):
        with self.tf.device('/CPU:0'):
            expected = float(self.cpu(self.tf.convert_to_tensor(pixels(raw)), training=False).numpy().ravel()[0])
        with self.tf.device('/GPU:0'):
            warm = self.tf.convert_to_tensor(raw)
            actual = float(self.infer(warm).numpy().ravel()[0])
        self.validate(actual, expected)
        return expected

    @staticmethod
    def validate(actual, expected):
        assert np.isfinite(actual)
        assert abs(actual - expected) <= 1e-4 + 1e-4 * abs(expected), (actual, expected)
        assert (actual >= 0) == (expected >= 0)

    def run(self, transport, delay=False, profile=False, validate_bytes=None, stale=False):
        transport.wait_input()
        if validate_bytes is not None:
            # Admission only: an intrusive D2H comparison proves external DMA
            # visibility before inference. Latency runs use the validated fence.
            np.testing.assert_array_equal(transport.read_gpu(), validate_bytes)
        raw = self.tf.experimental.dlpack.from_dlpack(transport.input_capsule())
        begin = time.monotonic_ns()
        marker = self.tf.profiler.experimental.Trace('combined_compute', _r=1) if profile else contextlib.nullcontext()
        with marker:
            score = self.infer(raw)
            # Export synchronizes the producer, as in the accepted R06 runtime.
            capsule = self.tf.experimental.dlpack.to_dlpack(score)
        end = time.monotonic_ns()
        if delay:
            if stale:
                generation = transport.snapshot()['csr_2'] - 1
                transport.publish(self.tf.experimental.dlpack.to_dlpack(score), generation)
            time.sleep(0.01)
            assert not (transport.snapshot()['csr_0'] & 8), 'Verdict before publication'
        transport.publish(capsule)
        return begin, end, time.monotonic_ns()

