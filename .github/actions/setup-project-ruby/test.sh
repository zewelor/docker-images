#!/usr/bin/env bash
set -euo pipefail

reader=${1:-$(dirname "$0")/read-version.sh}
fixture=$(mktemp)
trap 'rm -f -- "$fixture"' EXIT
old=$(printf 'a%.0s' {1..64})
new=$(printf 'b%.0s' {1..64})
slim="FROM ghcr.io/zewelor/ruby:4.0.10-slim@sha256:$old AS base"
distroless="FROM ghcr.io/zewelor/ruby:4.0.10-trixie-distroless@sha256:$new AS distroless"
divergent=${distroless/4.0.10/4.0.11}
dhi_dev="FROM dhi.io/ruby:\$RUBY_VERSION-debian13-dev@sha256:$old AS build-base"
dhi_live="FROM dhi.io/ruby:\${RUBY_VERSION}-debian13@sha256:$new AS runtime"

expect_version() {
  local name=$1 expected=$2 actual
  printf '%s\n' "${@:3}" > "$fixture"
  if ! actual=$(bash "$reader" "$fixture") || [[ "$actual" != "$expected" ]]; then
    printf '%s: expected %s, got %s\n' "$name" "$expected" "$actual" >&2
    exit 1
  fi
}

expect_error() {
  local name=$1 actual
  printf '%s\n' "${@:2}" > "$fixture"
  if actual=$(bash "$reader" "$fixture" 2>/dev/null) || [[ -n "$actual" ]]; then
    printf '%s: expected failure with no version, got %s\n' "$name" "$actual" >&2
    exit 1
  fi
}

expect_version 'Dottales slim and derived stage' 4.0.10 "$slim" 'FROM base AS live'
expect_version 'patch and digest change keeps the variant' 4.0.11 "${slim/4.0.10-slim@sha256:$old/4.0.11-slim@sha256:$new}" "${distroless/4.0.10/4.0.11}"
expect_version 'digest-only keeps the version' 4.0.10 "${slim/$old/$new}"
expect_version 'GHCR variants agree' 4.0.10 "$slim" "$distroless"
expect_version 'literal DHI variants agree' 4.0.10 "${dhi_dev/\$RUBY_VERSION/4.0.10}" "${dhi_live/\$\{RUBY_VERSION\}/4.0.10}"
expect_version 'shared ARG with DHI build and runtime' 4.0.10 'ARG RUBY_VERSION=4.0.10' "$dhi_dev" "$dhi_live"
expect_error 'no Ruby image' 'FROM node:26 AS tools'
expect_error 'invalid tag beside valid image' "$slim" "${distroless/4.0.10-trixie-distroless/latest}"
expect_error 'missing digest' "${slim/@sha256:$old/}"
expect_error 'invalid digest' "${slim/$old/abc}"
expect_error 'literal variants disagree' "$slim" "$divergent"
expect_error 'malformed FROM stage' "$slim extra"
expect_error 'continued FROM can hide a divergent version' "$slim" "FROM \\" "  ${divergent#FROM }"
expect_error 'continued platform flag' "$slim" "FROM --platform=linux/amd64\\" "  ${divergent#FROM }"
expect_error 'continued FROM keyword' "$slim" "FROM\\" "  ${divergent#FROM }"
expect_error 'continued image path' "$slim" "FROM dhi.io/\\" "ruby:4.0.11-debian13@sha256:$new AS runtime"
expect_error 'ARG missing' "$dhi_dev" "$dhi_live"
expect_error 'ARG malformed' 'ARG RUBY_VERSION=4.0' "$dhi_dev"
expect_error 'ARG ambiguous' 'ARG RUBY_VERSION=4.0.10' 'ARG RUBY_VERSION=4.0.11' "$dhi_live"
printf '19 Ruby version cases passed\n'
