#!/bin/bash
# Check a deployed relay end to end.
#
#   ./scripts/smoke.sh https://your-relay-host <relay-token> [audio-file]
#
# Your own OpenAI key comes from $OPENAI_API_KEY, because the relay holds none. Without an audio
# file it checks health, both refusal paths and /v1/models; with one it transcribes it, which is
# the only test that proves the whole path.

set -uo pipefail

base="${1:-}"
[[ -n "$base" ]] || { echo "usage: $0 https://your-relay-host [token] [audio-file]" >&2; exit 1; }
token="${2:-}"
audio="${3:-}"
pass=0 fail=0

check() {
  local name="$1" expected="$2" got="$3"
  if [[ "$got" == "$expected" ]]; then
    echo "  ok    $name ($got)"; pass=$((pass + 1))
  else
    echo "  FAIL  $name (expected $expected, got $got)"; fail=$((fail + 1))
  fi
}

code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }

key="${OPENAI_API_KEY:-}"
auth=(-H "Authorization: Bearer ${key:-none}")
gate=(-H "X-Relay-Token: $token")

echo "Relay $base"
check "health"                    200 "$(code "$base/healthz")"
check "no relay token refused"    401 "$(code "${auth[@]}" "$base/v1/models")"
check "bad relay token refused"   401 "$(code -H 'X-Relay-Token: nope' "${auth[@]}" "$base/v1/models")"
check "no openai key refused"     401 "$(code "${gate[@]}" "$base/v1/models")"
check "chat is not served"        404 "$(code -X POST "${gate[@]}" "${auth[@]}" "$base/v1/chat/completions")"

if [[ -z "$token" || -z "$key" ]]; then
  echo "  (need both a relay token and \$OPENAI_API_KEY to check the authorised path)"
else
  check "models with both"        200 "$(code "${gate[@]}" "${auth[@]}" "$base/v1/models")"
fi

if [[ -n "$audio" && -f "$audio" ]]; then
  echo ""
  echo "Transcribing $audio"
  curl -s -X POST "$base/v1/audio/transcriptions" \
    "${gate[@]}" "${auth[@]}" \
    -F "file=@$audio" \
    --form-string "model=gpt-transcribe" | head -c 600
  echo ""
fi

echo ""
echo "$pass passed, $fail failed"
[[ $fail -eq 0 ]]
