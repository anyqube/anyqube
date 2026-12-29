#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: verify.sh PACKAGE SHA256 KEYFILE
# Succeeds only if the package has this checksum and a valid signature by this key.
set -euo pipefail
[ $# = 3 ] || { echo "usage: $0 PACKAGE SHA256 KEYFILE" >&2; exit 2; }

echo "$2  $1" | sha256sum --check --quiet --strict

# A key database of our own: keys the system trusts must not count.
db=$(mktemp -d)
trap 'rm -rf "$db"' EXIT
rpmkeys --dbpath "$db" --import "$3"
# By default rpmkeys accepts a package without a signature. "all" requires one.
rpmkeys --dbpath "$db" --define '_pkgverify_level all' --checksig "$1"
