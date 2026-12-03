"""Build/deploy plumbing: the Datadog `env` and `version` tags (#21), the CI workflow (#86), compression (#105)
and the Rust engine's image and service (agent-rs)."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _lines(name: str) -> list[str]:
    return [line.strip() for line in (ROOT / name).read_text().splitlines()]


def test_compose_pins_prod_env_and_never_a_static_version():
    yaml = pytest.importorskip("yaml")
    text = (ROOT / "docker-compose.yml").read_text()
    service = yaml.safe_load(text)["services"]["pokemon-agent"]
    assert service["environment"]["DD_ENV"] == "${DD_ENV:-prod}"
    assert "DD_VERSION:" not in text and "DD_VERSION=" not in text


def test_compose_compresses_in_traefik_but_never_the_sse_stream():
    """Nothing else compresses in front of uvicorn (#105). Traefik's compress only excludes
    application/grpc by default, so the SSE stream is excluded by hand: its events are
    tiny (gzip makes each one bigger) and identity streams without relying on the
    compressor flushing every event."""
    yaml = pytest.importorskip("yaml")
    labels = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["pokemon-agent"]["labels"]
    label = dict(item.split("=", 1) for item in labels)
    assert label["traefik.http.middlewares.mcpokedex-compress.compress"] == "true"
    excluded = label["traefik.http.middlewares.mcpokedex-compress.compress.excludedcontenttypes"]
    assert "text/event-stream" in excluded.split(",")
    # Only the HTTPS router serves content; the HTTP one only redirects.
    assert label["traefik.http.routers.mcpokedex.middlewares"].split(",") == ["mcpokedex-compress"]
    assert "mcpokedex-compress" not in label["traefik.http.routers.mcpokedex-http.middlewares"]


def test_backend_does_not_compress_too():
    """One compressor: GZipMiddleware in the app would compress before Traefik sees it."""
    main = (ROOT / "backend" / "main.py").read_text()
    assert "GZipMiddleware" not in main


def test_dockerignore_reincludes_only_git_refs():
    lines = _lines(".dockerignore")
    assert ".git" in lines
    git_exceptions = {line for line in lines if line.startswith("!.git")}
    # Never .git/config (a clone URL can embed credentials) nor the whole directory.
    assert git_exceptions == {"!.git/HEAD", "!.git/packed-refs", "!.git/shallow", "!.git/refs/heads"}
    assert lines.index(".git") < min(lines.index(line) for line in git_exceptions)


def test_dockerfile_copies_optional_git_slice_into_runtime():
    dockerfile = (ROOT / "Dockerfile").read_text()
    runtime = dockerfile.split("AS runtime", 1)[1]
    assert "COPY --chown=appuser:appgroup .gi[t] ./.git/" in runtime


def test_ci_uses_the_toolchain_of_the_image():
    """CI must test what the image runs: same uv, same Python, same Node major."""
    dockerfile = (ROOT / "Dockerfile").read_text()
    ci = CI.read_text()
    uv = re.search(r"ghcr\.io/astral-sh/uv:([\d.]+)", dockerfile).group(1)
    python = re.search(r"FROM python:(\d+\.\d+)", dockerfile).group(1)
    node = re.search(r"FROM node:(\d+)", dockerfile).group(1)
    assert re.findall(r'^\s+version: "([\d.]+)"$', ci, re.M) == [uv]
    assert re.findall(r'^\s+python-version: "([\d.]+)"$', ci, re.M) == [python]
    assert set(re.findall(r"^\s+node-version: (\d+)$", ci, re.M)) == {node}


def test_ci_has_no_secrets_no_live_evals_and_pinned_actions():
    ci = CI.read_text()
    # The evals call Groq (tokens, and the org blocks its key at a spend threshold).
    assert "secrets." not in ci and "backend.evals" not in ci and "GROQ_API_KEY" not in ci
    # Telemetry is off without these; CI must never export spans.
    assert "DD_API_KEY" not in ci and "PHOENIX_COLLECTOR_ENDPOINT" not in ci
    uses = re.findall(r"^\s+- uses: (\S+)", ci, re.M)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action) for action in uses)
    assert re.search(r"^permissions:\n  contents: read$", ci, re.M)


# --- the Rust engine (agent-rs) ---------------------------------------------------------


def test_rust_toolchain_is_the_same_everywhere():
    """One Rust version: rust-toolchain.toml (local and CI, through rustup) and the image."""
    toolchain = re.search(r'^channel = "([\d.]+)"$', (ROOT / "rust-toolchain.toml").read_text(), re.M).group(1)
    image = re.search(r"^FROM rust:([\d.]+)-", (ROOT / "agent-rs" / "Dockerfile").read_text(), re.M).group(1)
    assert image == toolchain
    # CI installs what the file names instead of pinning a version of its own.
    ci = CI.read_text()
    assert "rustup toolchain install" in ci and "dtolnay" not in ci and "rust-toolchain@" not in ci
    msrv = re.search(r'^rust-version = "([\d.]+)"$', (ROOT / "agent-rs" / "Cargo.toml").read_text(), re.M).group(1)
    assert tuple(map(int, toolchain.split(".")[:2])) >= tuple(map(int, msrv.split(".")))


def test_rust_dependencies_are_locked():
    """The Strands SDK is a 0.x preview: exact versions, and builds that refuse to resolve others."""
    manifest = (ROOT / "agent-rs" / "Cargo.toml").read_text()
    for crate in ("strands", "strands-harness"):
        assert re.search(rf'^{crate} = {{ version = "=\d+\.\d+\.\d+", default-features = false', manifest, re.M), crate
    assert (ROOT / "agent-rs" / "Cargo.lock").is_file()
    assert "cargo build --release --locked" in (ROOT / "agent-rs" / "Dockerfile").read_text()
    ci = CI.read_text()
    assert "cargo test --manifest-path agent-rs/Cargo.toml --locked" in ci
    # The image is built on the production host: CI is the only place that tries it first.
    assert "docker build --tag agent-rs:ci ./agent-rs" in ci
    assert "cargo clippy --manifest-path agent-rs/Cargo.toml --locked" in ci


def test_rust_engine_is_reachable_only_from_the_app():
    yaml = pytest.importorskip("yaml")
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    engine, app = compose["services"]["agent-rs"], compose["services"]["pokemon-agent"]
    # Not routed by Traefik and not on the network other apps share.
    assert "labels" not in engine and "ports" not in engine
    assert engine["networks"] == ["engines"]
    assert "external" not in (compose["networks"]["engines"] or {})
    assert set(app["networks"]) == {"dokploy-network", "engines"}
    # With two networks Traefik has to be told which one reaches the app.
    assert "traefik.docker.network=dokploy-network" in app["labels"]
    # Opt-in: a deploy without the profile is the app alone, and nothing waits for the engine.
    assert engine["profiles"] == ["rust"]
    assert "depends_on" not in app


def test_rust_engine_gets_no_secret_it_does_not_need():
    """Never env_file: .env also holds API_KEY, ADMIN_API_KEY and the Phoenix keys."""
    yaml = pytest.importorskip("yaml")
    engine = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["agent-rs"]
    assert "env_file" not in engine
    assert set(engine["environment"]) == {"GROQ_API_KEY", "AGENT_RS_TOKEN", "MCP_SERVER_URL", "SESSION_TTL_SECONDS"}
    # ${VAR:-}: a missing variable must not break `docker compose config` for the app alone.
    assert all(re.fullmatch(r"\$\{[A-Z_]+:-\}", value) for value in engine["environment"].values())


def test_rust_image_runs_unprivileged_and_checks_itself():
    dockerfile = (ROOT / "agent-rs" / "Dockerfile").read_text()
    runtime = dockerfile.split("AS runtime", 1)[1]
    assert "USER appuser" in runtime
    assert 'CMD ["agent-rs", "--healthcheck"]' in runtime
    assert "ca-certificates" in runtime
    # The app's image does not carry the Rust sources.
    assert "agent-rs/" in _lines(".dockerignore")
