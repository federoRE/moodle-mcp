#!/usr/bin/env bash
# Stampa lo SHA del commit a cui punta il tag $1 sul remoto `origin`, oppure
# niente se il tag non esiste. Per i tag annotati (creati con `git tag -a`)
# usa la riga «^{}», cioè il commit, e non l'oggetto tag.
set -euo pipefail

tag="${1:?uso: remote-tag-sha.sh <tag>}"
refs="$(git ls-remote --tags origin "refs/tags/$tag" "refs/tags/$tag^{}")"
peeled="$(awk -v r="refs/tags/$tag^{}" '$2 == r { print $1 }' <<<"$refs")"
plain="$(awk -v r="refs/tags/$tag" '$2 == r { print $1 }' <<<"$refs")"
echo "${peeled:-$plain}"
