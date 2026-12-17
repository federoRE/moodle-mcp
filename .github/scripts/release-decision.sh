#!/usr/bin/env bash
# Decide what a push publishes (see README, section "Releases").
#
# Input (environment variables):
#   REF_TYPE        branch | tag
#   REF_NAME        branch or tag name
#   DEFAULT_BRANCH  usually main
#   SHA             pushed commit
#   VERSION         version to publish (from pyproject.toml, or from the tag)
#   TAG_SHA         commit of tag v$VERSION on the remote; empty if it does not exist
#
# Output: key=value lines in $GITHUB_OUTPUT (stdout if unset); log messages go
# to stdout.
#   release  the `tag` job must create (or find) v$VERSION on this commit
#   build    a build job is needed (for :latest and/or the versioned image)
set -euo pipefail

: "${REF_TYPE:?}" "${REF_NAME:?}" "${DEFAULT_BRANCH:?}" "${SHA:?}" "${VERSION:?}"
TAG_SHA="${TAG_SHA:-}"
out="${GITHUB_OUTPUT:-/dev/stdout}"

semver='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?$'
if [[ ! "$VERSION" =~ $semver ]]; then
  echo "::error::Invalid version: '$VERSION' (expected X.Y.Z or X.Y.Z-beta.N)"
  exit 1
fi

tag="v$VERSION"
prerelease=false; [[ "$VERSION" == *-* ]] && prerelease=true
is_main=false; [[ "$REF_TYPE" == branch && "$REF_NAME" == "$DEFAULT_BRANCH" ]] && is_main=true
ref_is_tag=false; [[ "$REF_TYPE" == tag ]] && ref_is_tag=true

release=false
if $ref_is_tag; then
  echo "Tag $tag created manually: image and Release for $tag."
elif ! $is_main && ! $prerelease; then
  echo "::notice::$VERSION is a stable version: it is tagged only from $DEFAULT_BRANCH. Use a beta (X.Y.Z-beta.N) on this branch."
elif [[ -z "$TAG_SHA" ]]; then
  release=true
  echo "$tag does not exist yet: creating it on ${SHA:0:7}."
elif [[ "$TAG_SHA" == "$SHA" ]]; then
  release=true
  echo "$tag already points to this commit: rebuilding the image and completing the Release if missing."
else
  echo "::notice::$tag already exists on ${TAG_SHA:0:7}: this push publishes no versioned image."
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
