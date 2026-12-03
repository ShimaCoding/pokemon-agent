#!/bin/sh
# Runs the Rust engine for local development. The binary reads only its environment, so the
# Groq key comes from the repository's .env, as the backend gets it from load_dotenv().
# Port: AGENT_RS_PORT (default 8787). Sessions: AGENT_RS_SESSIONS_DIR (default data/sessions-rs).
set -e
cd "$(dirname "$0")/.."
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi
exec cargo run --release --manifest-path agent-rs/Cargo.toml
