#!/bin/sh
# Start Jarvis on a cloud host. Keys come from environment variables and are
# written to Jarvis's usual settings files in this container only.
set -e
if [ -z "${DATABASE_URL:-}" ] || [ -z "${GEMINI_API_KEY:-}" ]; then
  echo "Jarvis can't start: set DATABASE_URL (Neon) and GEMINI_API_KEY in the host's Environment page." >&2
  exit 1
fi
mkdir -p "$HOME/.openjarvis"
umask 077
: > "$HOME/.openjarvis/cloud-keys.env"
for k in GEMINI_API_KEY NIM_API_KEY CLOUDFLARE_ACCOUNT_ID CLOUDFLARE_API_TOKEN POLLINATIONS_API_KEY TAVILY_API_KEY; do
  eval v=\"\${$k:-}\"
  if [ -n "$v" ]; then printf '%s=%s\n' "$k" "$v" >> "$HOME/.openjarvis/cloud-keys.env"; fi
done
# no local models on a cloud host: Gemini first, NVIDIA as the backup
cat > "$HOME/.openjarvis/config.toml" <<TOML
[engine]
default = "cloud"

[intelligence]
default_model = "${JARVIS_DEFAULT_MODEL:-gemini-flash-lite-latest}"
TOML
# the address used in password-reset emails (Render provides its own)
export JARVIS_PUBLIC_URL="${JARVIS_PUBLIC_URL:-${RENDER_EXTERNAL_URL:-}}"
# binding to the internet needs a service key; make a random one if none is set
if [ -z "${OPENJARVIS_API_KEY:-}" ]; then
  OPENJARVIS_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
  export OPENJARVIS_API_KEY
fi
# the key is in cloud-keys.env now; Jarvis reads it from there, as on a PC
unset NIM_API_KEY
# every visitor comes from the internet, and the server is small (512 MB)
export JARVIS_CLOUD_HOST=1
export JARVIS_MAX_FILE_MB="${JARVIS_MAX_FILE_MB:-20}"
export JARVIS_MAX_FOLDER_CHARS="${JARVIS_MAX_FOLDER_CHARS:-6000000}"
export JARVIS_FILE_CACHE_CHARS="${JARVIS_FILE_CACHE_CHARS:-12000000}"
export MALLOC_ARENA_MAX=2
export JARVIS_VISITOR_UPLOAD_MB_PER_DAY="${JARVIS_VISITOR_UPLOAD_MB_PER_DAY:-100}"
exec python -c "import sys; from openjarvis.cli import main; sys.argv=['jarvis','serve','--host','0.0.0.0','--port','${PORT:-10000}']; main()"
