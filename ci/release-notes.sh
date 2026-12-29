#!/bin/sh
# Release notes for TAG on stdout: the non-merge commits since the previous v*
# tag (upstream's included), grouped by conventional commit type.
# Usage: ci/release-notes.sh TAG [IMAGE_REF]
set -eu
tag=$1
image_ref=${2:-}
prev=$(git describe --tags --abbrev=0 --match 'v*' "$tag^")

echo "## Changes"
# Subjects are untrusted: awk only reads them as data. Backticks are replaced
# and @mentions/#refs wrapped in code spans, so they neither ping nor link.
git log --no-merges --format='%h%x09%s' "$prev..$tag" | awk '
BEGIN {
  title["feat"] = "Features"; title["fix"] = "Bug fixes"; title["docs"] = "Documentation"
  title["ci"] = title["build"] = title["chore"] = "Build and CI"
  n = split("Features|Bug fixes|Documentation|Build and CI|Other changes", order, "|")
}
{
  i = index($0, "\t"); sha = substr($0, 1, i - 1); s = substr($0, i + 1)
  group = "Other changes"
  if (match(s, /^[a-z]+(\([^)]*\))?!?: /)) {
    type = s; sub(/[(!:].*/, "", type)
    if (type in title) group = title[type]
    s = substr(s, RLENGTH + 1)
  }
  gsub(/`/, "\047", s)
  gsub(/[@#][A-Za-z0-9_\/-]+/, "`&`", s)
  lines[group] = lines[group] "* " toupper(substr(s, 1, 1)) substr(s, 2) " (" sha ")\n"
}
END {
  for (k = 1; k <= n; k++)
    if (order[k] in lines) printf "\n### %s\n%s", order[k], lines[order[k]]
}'

if [ -n "$image_ref" ]; then
  printf '\n### Docker image\n\n```\ndocker pull %s\n```\n' "$image_ref"
fi
printf '\n**Full changelog**: https://github.com/%s/compare/%s...%s\n' \
  "${GITHUB_REPOSITORY:?}" "$prev" "$tag"
