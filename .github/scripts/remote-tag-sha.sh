#!/usr/bin/env bash
# Print the SHA of the commit that tag $1 points to on the `origin` remote, or
# nothing if the tag does not exist. For annotated tags (`git tag -a`) it uses
# the peeled "^{}" line, i.e. the commit rather than the tag object.
set -euo pipefail

tag="${1:?usage: remote-tag-sha.sh <tag>}"
refs="$(git ls-remote --tags origin "refs/tags/$tag" "refs/tags/$tag^{}")"
peeled="$(awk -v r="refs/tags/$tag^{}" '$2 == r { print $1 }' <<<"$refs")"
plain="$(awk -v r="refs/tags/$tag" '$2 == r { print $1 }' <<<"$refs")"
echo "${peeled:-$plain}"
