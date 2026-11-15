#!/usr/bin/env python3
"""Reconnect local Codex daemons after a shared-NFS home host handoff."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import time
import uuid


def socket_inodes(process):
    result = set()
    try:
        for entry in (process / 'fd').iterdir():
            try:
                target = os.readlink(entry)
            except OSError:
                continue
            if target.startswith('socket:[') and target.endswith(']'):
                result.add(target[8:-1])
    except OSError:
        pass
    return result


def local_daemons(proc=Path('/proc'), uid=None):
    if uid is None:
        uid = os.getuid()
    endpoints = {}
    for line in (proc / 'net/unix').read_text().splitlines()[1:]:
        fields = line.split(maxsplit=7)
        if len(fields) == 8 and fields[3] == '00010000':
            endpoints[fields[6]] = fields[7]
    result = []
    for process in proc.glob('[0-9]*'):
        try:
            if process.stat().st_uid != uid:
                continue
            arguments = (process / 'cmdline').read_bytes().split(b'\0')
            # Match the managed server, excluding its updater and CLI clients.
            if b'app-server' not in arguments or b'--managed-daemon' not in arguments:
                continue
            index = arguments.index(b'app-server')
            if arguments[index + 1:index + 2] != [b'--listen']:
                continue
            fields = (process / 'stat').read_text().rsplit(')', 1)[1].split()
            if fields[0] == 'Z':
                continue
            prefix = f'/tmp/codex-daemon-{uid}/'
            addresses = [endpoints[inode] for inode in socket_inodes(process)
                         if inode in endpoints and endpoints[inode].startswith(prefix)]
            for address in addresses:
                path = Path(address)
                info = path.stat()
                if info.st_uid == uid and stat.S_ISSOCK(info.st_mode):
                    result.append(dict(pid=int(process.name), start_ticks=fields[19], socket=address))
        except (OSError, ValueError, IndexError):
            continue
    return result


def repair_link(codex_home, address):
    directory = codex_home / 'app-server-control'
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != os.getuid():
        raise RuntimeError('Unexpected control directory ownership or symlink')
    public = directory / 'app-server-control.sock'
    if public.is_symlink() and os.readlink(public) == address:
        return False
    if public.exists() and not public.is_symlink():
        raise RuntimeError('Refusing to replace a non-symlink control endpoint')
    temporary = directory / ('.handoff-' + uuid.uuid4().hex)
    temporary.symlink_to(address)
    try:
        os.replace(temporary, public)
    finally:
        temporary.unlink(missing_ok=True)
    return True


@contextmanager
def handoff_lock(codex_home):
    with (codex_home / 'host-handoff.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def ensure_local_server(codex_home, codex='codex', discover=local_daemons,
                        run=subprocess.run, record=print):
    servers = discover()
    if len(servers) > 1:
        raise RuntimeError('Multiple local managed endpoints; inspect before selecting one')
    if servers:
        server = servers[0]
        changed = repair_link(codex_home, server['socket'])
        result = run([codex, 'app-server', 'daemon', 'version'],
                     capture_output=True, text=True, timeout=15)
        if result.returncode:
            raise RuntimeError('Local daemon is alive but its control handshake failed: ' + result.stderr.strip())
        record(f'Connected to local Codex daemon PID {server["pid"]}' +
               ('; restored shared control link.' if changed else '.'))
        return server
    run([codex, 'app-server', 'daemon', 'start'], check=True, timeout=60)
    servers = discover()
    if len(servers) != 1:
        raise RuntimeError('Daemon start did not produce exactly one identifiable local server')
    repair_link(codex_home, servers[0]['socket'])
    return servers[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['up', 'down', 'check'])
    parser.add_argument('--check', action='store_true', help='Connect without opening the terminal UI')
    args = parser.parse_args()
    codex_home = Path(os.environ.get('CODEX_HOME', str(Path.home() / '.codex')))
    with handoff_lock(codex_home):
        if args.action == 'down':
            servers = local_daemons()
            if not servers:
                print('No managed Codex daemon on this host.')
                return 0
            if len(servers) != 1:
                raise RuntimeError('Multiple local daemons; inspect before stopping')
            repair_link(codex_home, servers[0]['socket'])
            # Use the native graceful-stop implementation; no process-name kills.
            return subprocess.run(['codex', 'app-server', 'daemon', 'stop']).returncode
        ensure_local_server(codex_home)
    if args.action == 'check' or args.check:
        return 0
    # Release the handoff mutex before entering the long-lived UI. Keep the same
    # CODEX_HOME, credentials, configuration and shared conversation history.
    os.execvp('codex', ['codex', 'agents'])


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print('ACTION REQUIRED: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
