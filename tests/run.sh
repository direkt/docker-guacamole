#!/bin/sh
# Builds the image and runs the test suite against it. Arguments go to pytest:
#
#   tests/run.sh                    everything
#   tests/run.sh -m static          only the checks that need no image
#   tests/run.sh -m 'not upgrade'   without downloading an older image
#   tests/run.sh -k vnc -x          tests matching "vnc", stop at the first failure
#
# Set GUAC_IMAGE to test an existing image rather than building one.
set -eu

tests="$(cd "$(dirname "$0")" && pwd)"
venv="$tests/.venv"

if ! cmp -s "$tests/requirements.txt" "$venv/requirements.txt"; then
  python3 -m venv --clear "$venv"
  "$venv/bin/pip" install -q --disable-pip-version-check -r "$tests/requirements.txt"
  cp "$tests/requirements.txt" "$venv/requirements.txt"
fi

if [ "$*" != "-m static" ] && [ -z "${GUAC_IMAGE:-}" ]; then
  GUAC_IMAGE=guacamole:test
  docker buildx build --load -t "$GUAC_IMAGE" "$tests/.."
fi
export GUAC_IMAGE="${GUAC_IMAGE:-guacamole:test}"

cd "$tests"
exec "$venv/bin/python" -m pytest "$@"
