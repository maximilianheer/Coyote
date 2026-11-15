#!/bin/bash
# One-time administrator installation on the booked GPU host.
set -euo pipefail
if [[ $EUID -ne 0 ]]; then
    echo 'Run this reviewed installer as an administrator on the GPU host.' >&2
    exit 1
fi
if [[ $(hostname) != hacc-gpu-u55c-01.inf.ethz.ch ]]; then
    echo 'Wrong host: the helper belongs on hacc-gpu-u55c-01.inf.ethz.ch.' >&2
    exit 1
fi
helper_source=$(cd -- "$(dirname -- "$0")" && pwd)/coyote-bench-process-inspect
helper_destination=/usr/local/sbin/coyote-bench-process-inspect
policy_destination=/etc/sudoers.d/coyote-bench-process-inspect
policy_staging=$(mktemp /etc/sudoers.d/.coyote-bench-inspector.XXXXXX)
trap 'rm -f -- "$policy_staging"' EXIT
printf '%s\n' 'sdeheredia ALL=(root) NOPASSWD: /usr/local/sbin/coyote-bench-process-inspect' > "$policy_staging"
chmod 0440 "$policy_staging"
visudo -cf "$policy_staging"
# A local root-owned copy, never an executable path on user-writable NFS.
install -o root -g root -m 0755 -- "$helper_source" "$helper_destination"
install -o root -g root -m 0440 -- "$policy_staging" "$policy_destination"
sha256sum "$helper_destination"
echo 'Installed the fixed read-only process inspector; no devices were accessed.'
