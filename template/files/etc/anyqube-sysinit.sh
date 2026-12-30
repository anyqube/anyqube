#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Runs in the VM. Starts a copy of the Qubes script without its wait for a Xen device, which
# would never end here. The arguments are only for the unit test.
set -euo pipefail
script=${1:-/usr/lib/qubes/init/qubes-sysinit.sh}
copy=${2:-/run/anyqube-qubes-sysinit.sh}
wait='while [ ! -e /dev/xen/xenbus ]; do
  sleep 0.1
done
'
text=$(cat "$script")$'\n'
rest=${text/"$wait"/}
# A new template could wait in another way, or for something else of Xen.
if [ "$rest" = "$text" ] || [[ $rest = *xenbus\ ]* ]]; then
    echo "$script does not have the known wait for Xen exactly once" >&2
    exit 1
fi
printf %s "$rest" > "$copy"
exec /bin/bash "$copy"
