"""Apply the small-smoke policy to a fresh copy of the OPT12/OPT17 adapter.

No model, transport implementation, timestamp or measurement loop is changed.
Exact replacement checks prevent silently adapting an incompatible source version.
"""

from pathlib import Path


def replace(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise ValueError('Unexpected adapter version: ' + str(path))
    path.write_text(text.replace(before, after))


def install(bundle):
    adapter = Path(bundle) / 'adapter'
    gpu = adapter / 'opt17'
    replace(gpu / 'adapter.py',
            '    worker(request, request_path, "gpu", "gpu_only")',
            '    if request.get("execution_policy", "strict") != "iterative":\n'
            '        worker(request, request_path, "gpu", "gpu_only")')
    replace(gpu / 'adapter.py',
            '    require(read(root.parent / "gpu_only/gpu_gate.json")["status"] == "passed", "GPU gate required before programming")',
            '    if request.get("execution_policy", "strict") != "iterative":\n'
            '        require(read(root.parent / "gpu_only/gpu_gate.json")["status"] == "passed", "GPU gate required before programming")')
    replace(gpu / 'adapter.py',
            '"checks": ["device/leases/reservation", "compiled runtime", "actual-model GPU-only admission"]',
            '"checks": ["device/leases/reservation", "compiled runtime"],\n'
            '            "gpu_only_qualification": "deferred" if request.get("execution_policy") == "iterative" else "passed"')
    replace(gpu / 'repeated.py', 'def qualification_cases(cases):',
            'def qualification_cases(cases, iterative=False):')
    replace(gpu / 'repeated.py', '    return changes + cases',
            '    if iterative:\n'
            '        # Framework selects up to four size/boundary cases. The four\n'
            '        # changing 64-byte patterns expose stale-slot reuse.\n'
            '        cases = cases[:4]\n'
            '    return changes + cases')
    replace(gpu / 'repeated.py', '            cases = qualification_cases(cases)',
            '            cases = qualification_cases(cases, request.get("execution_policy") == "iterative")')
    replace(gpu / 'provisional.py', "    stage = request['stage']",
            "    stage = request['stage']\n    iterative = request.get('execution_policy', 'strict') == 'iterative'")
    replace(gpu / 'provisional.py',
            "        adapter.worker(request, request_path, 'qualify', 'changing_inputs', trace=True)",
            "        adapter.worker(request, request_path, 'qualify', 'changing_inputs', trace=not iterative)")
    replace(gpu / 'provisional.py', "            'finite prequeue HIP trace'], 'ordering_attestation': 'not_passed; explicitly waived'})",
            "            'finite prequeue HIP trace' if not iterative else 'short correctness smoke'],\n"
            "            'execution_policy': request.get('execution_policy', 'strict'),\n"
            "            'deferred_checks': ['separate GPU qualification', 'HIP trace audit',\n"
            "                                'exhaustive admission', 'postcollection qualification'] if iterative else [],\n"
            "            'ordering_attestation': 'not_passed; explicitly waived'})")
    replace(gpu / 'provisional.py',
            "        # Postcollection correctness remains separate from timed observations.",
            "        if iterative:\n"
            "            return {'status': 'passed', 'checks': ['per-trial score/drain checks',\n"
            "                    'trial counts and timestamps'], 'scientific_promotion': False}\n"
            "        # Postcollection correctness remains separate from timed observations.")
    fpga = adapter / 'opt12/adapter.py'
    replace(fpga, "str(20 if mode == 'admission' else request['protocol']['repetitions'])",
            "str((1 if request.get('execution_policy') == 'iterative' else 20) if mode == 'admission' else request['protocol']['repetitions'])")
    replace(fpga, "    if stage == 'admit':\n        for window in (1, 4):",
            "    if stage == 'admit':\n"
            "        if request.get('execution_policy') == 'iterative':\n"
            "            # Known reference cases, one pass at the production window.\n"
            "            source = Path(settings['admission_manifest'])\n"
            "            lines = source.read_text().splitlines()\n"
            "            header = lines[:1] if lines and lines[0].split('\\t')[0] == 'id' else []\n"
            "            rows = [line for line in lines[len(header):] if line.strip()]\n"
            "            ordered = sorted(rows, key=lambda line: int(line.split('\\t')[3]))\n"
            "            boundary = 4 * 1024 * 1024\n"
            "            below = [line for line in ordered if int(line.split('\\t')[3]) < boundary]\n"
            "            above = [line for line in ordered if int(line.split('\\t')[3]) >= boundary]\n"
            "            selected = ordered[:4] + below[-1:] + above[:1] + ordered[-1:]\n"
            "            smoke = Path(request['attempt_dir']) / 'smoke.tsv'\n"
            "            smoke.write_text('\\n'.join(header + list(dict.fromkeys(selected))) + '\\n')\n"
            "            native(request, 'admission', smoke, 4, 'native_smoke')\n"
            "            return dict(status='passed', checks=['short changing-input correctness smoke',\n"
            "                        'exact output/reference parity', 'normal completion'],\n"
            "                        deferred_checks=['full admission matrix', 'additional request windows'])\n"
            "        for window in (1, 4):")
