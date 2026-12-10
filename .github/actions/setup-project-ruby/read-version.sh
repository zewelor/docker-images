#!/usr/bin/env bash
set -euo pipefail

file=$1
number='[0-9]+\.[0-9]+\.[0-9]+'
pinned_tag='(-[[:alnum:]_][[:alnum:]_.-]*)?@sha256:[a-f0-9]{64}'
stage_alias='^AS[[:blank:]]+[[:alnum:]_][[:alnum:]_.-]*$'
arg_reference='([$]RUBY_VERSION|[$]\{RUBY_VERSION\})'
arg_version=
version=
seen_from=false

fail() {
  printf '%s: %s\n' "$file" "$1" >&2
  exit 1
}

while read -r instruction operand arguments || [[ -n "$instruction" ]]; do
  case ${instruction^^} in
    ARG)
      if ! $seen_from && [[ "$operand" == RUBY_VERSION || "$operand" == RUBY_VERSION=* ]]; then
        if [[ -n "$arg_version" || -n "$arguments" || ! "$operand" =~ ^RUBY_VERSION=($number)$ ]]; then
          fail 'expected one global ARG RUBY_VERSION=x.y.z'
        fi
        arg_version=${BASH_REMATCH[1]}
      fi
      ;;
    FROM|FROM\\)
      seen_from=true
      if [[ "$instruction" == *\\ || "$operand" == *\\ || "$arguments" == *\\ ]]; then
        fail 'expected a single-line FROM instruction'
      fi
      if [[ "$operand" == --platform=* ]]; then
        read -r operand arguments <<< "$arguments"
      fi
      case ${operand%%[:@]*} in
        ghcr.io/zewelor/ruby|dhi.io/ruby) ;;
        *) continue ;;
      esac

      if [[ -n "$arguments" && ! "${arguments^^}" =~ $stage_alias ]]; then
        fail "invalid Ruby base image stage: $arguments"
      fi
      tag=${operand#*:}
      if [[ "$tag" =~ ^($number)$pinned_tag$ ]]; then
        image_version=${BASH_REMATCH[1]}
      elif [[ "$tag" =~ ^$arg_reference$pinned_tag$ && -n "$arg_version" ]]; then
        image_version=$arg_version
      else
        fail "invalid Ruby base image reference: $operand"
      fi
      if [[ -n "$version" && "$version" != "$image_version" ]]; then
        fail "Ruby base images disagree: $version and $image_version"
      fi
      version=$image_version
      ;;
  esac
done < "$file"

[[ -n "$version" ]] || fail 'no supported Ruby base image found'
printf '%s\n' "$version"
