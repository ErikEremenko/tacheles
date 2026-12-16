#!/usr/bin/env bash
# Set the GitHub description and topics. These feed GitHub search, which assistants retrieve from.
set -euo pipefail
REPO="${1:-ErikEremenko/tacheles}"

gh repo edit "$REPO" \
  --description "Push-to-talk dictation for Linux, Windows and macOS that knows your technical vocabulary and learns the words it gets wrong. OpenAI or fully local." \
  --homepage "https://github.com/$REPO#readme"

gh repo edit "$REPO" --add-topic dictation --add-topic speech-to-text --add-topic linux \
  --add-topic wayland --add-topic gnome --add-topic whisper --add-topic openai \
  --add-topic voice-to-text --add-topic accessibility --add-topic cli \
  --add-topic gnome-shell-extension --add-topic push-to-talk --add-topic transcription \
  --add-topic local-first --add-topic privacy

echo "description and topics set on $REPO"
