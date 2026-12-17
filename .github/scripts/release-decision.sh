#!/usr/bin/env bash
# Decide cosa pubblica un push (v. README, sezione "Rilascio").
#
# Ingresso (variabili d'ambiente):
#   REF_TYPE        branch | tag
#   REF_NAME        nome del branch o del tag
#   DEFAULT_BRANCH  di solito main
#   SHA             commit del push
#   VERSION         versione da pubblicare (da pyproject.toml, o dal tag)
#   TAG_SHA         commit del tag v$VERSION sul remoto; vuoto se non esiste
#
# Uscita: righe chiave=valore in $GITHUB_OUTPUT (stdout se non è impostata);
# i messaggi per il log vanno su stdout.
#   release  il job `tag` deve creare (o ritrovare) v$VERSION su questo commit
#   build    serve un job di build (per :latest e/o per l'immagine versionata)
set -euo pipefail

: "${REF_TYPE:?}" "${REF_NAME:?}" "${DEFAULT_BRANCH:?}" "${SHA:?}" "${VERSION:?}"
TAG_SHA="${TAG_SHA:-}"
out="${GITHUB_OUTPUT:-/dev/stdout}"

semver='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?$'
if [[ ! "$VERSION" =~ $semver ]]; then
  echo "::error::Versione non valida: '$VERSION' (atteso X.Y.Z oppure X.Y.Z-beta.N)"
  exit 1
fi

tag="v$VERSION"
prerelease=false; [[ "$VERSION" == *-* ]] && prerelease=true
is_main=false; [[ "$REF_TYPE" == branch && "$REF_NAME" == "$DEFAULT_BRANCH" ]] && is_main=true
ref_is_tag=false; [[ "$REF_TYPE" == tag ]] && ref_is_tag=true

release=false
if $ref_is_tag; then
  echo "Tag $tag creato a mano: immagine e Release per $tag."
elif ! $is_main && ! $prerelease; then
  echo "::notice::$VERSION è una versione stabile: si tagga solo da $DEFAULT_BRANCH. Su questo branch usa una beta (X.Y.Z-beta.N)."
elif [[ -z "$TAG_SHA" ]]; then
  release=true
  echo "$tag non esiste ancora: lo creo su ${SHA:0:7}."
elif [[ "$TAG_SHA" == "$SHA" ]]; then
  release=true
  echo "$tag punta già a questo commit: ricostruisco l'immagine e completo la Release se manca."
else
  echo "::notice::$tag esiste già su ${TAG_SHA:0:7}: questo push non pubblica l'immagine versionata."
fi

build=false
if $ref_is_tag || $is_main || $release; then build=true; fi

{
  echo "version=$VERSION"
  echo "tag=$tag"
  echo "prerelease=$prerelease"
  echo "is_main=$is_main"
  echo "ref_is_tag=$ref_is_tag"
  echo "release=$release"
  echo "build=$build"
} >> "$out"
