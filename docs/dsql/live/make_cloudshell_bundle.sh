#!/usr/bin/env bash
# Builds the CloudShell bundle for the phase 0 probes (C-15) from git objects
# only, so the same commits always give the same SHA-256 (agent C can rebuild it).
#
#   bash docs/dsql/live/make_cloudshell_bundle.sh CODE_COMMIT REQUIREMENTS_COMMIT OUTPUT.tar.gz
#
# Contents: dsql_dev.sh at the top, docs/dsql/phase0 without its tests, and
# agent B's devtools/requirements-dsql-live.txt. No secret, no state, no results.

set -euo pipefail
umask 077

if [ "$#" -ne 3 ]; then
  printf 'usage: %s CODE_COMMIT REQUIREMENTS_COMMIT OUTPUT.tar.gz\n' "$0" >&2
  exit 2
fi
CODE_COMMIT="$1"
REQUIREMENTS_COMMIT="$2"
OUTPUT="$3"
REPO="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
STAGE="$(mktemp -d)"
trap 'rm -rf "${STAGE}"' EXIT

mkdir -p "${STAGE}/bundle/devtools"
git -C "${REPO}" archive "${CODE_COMMIT}" docs/dsql/phase0 | tar -x -C "${STAGE}/bundle"
rm -rf "${STAGE}/bundle/docs/dsql/phase0/tests"
git -C "${REPO}" show "${CODE_COMMIT}:docs/dsql/live/dsql_dev.sh" > "${STAGE}/bundle/dsql_dev.sh"
git -C "${REPO}" show "${REQUIREMENTS_COMMIT}:devtools/requirements-dsql-live.txt" \
  > "${STAGE}/bundle/devtools/requirements-dsql-live.txt"

# Reproducible archive: fixed order, owner, mode and time; gzip without a name or time.
STAMP="$(git -C "${REPO}" log -1 --format=%ct "${CODE_COMMIT}")"
tar -C "${STAGE}" --sort=name --mtime="@${STAMP}" --owner=0 --group=0 --numeric-owner \
  --mode='u+rwX,go-rwx' -cf - bundle | gzip -n -9 > "${OUTPUT}"
sha256sum "${OUTPUT}"
