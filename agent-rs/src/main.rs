//! The Rust engine of MCPokédex: Dexter on the Strands Rust SDK, as a sidecar of the FastAPI
//! backend.
//!
//! Only the backend talks to it (`backend/engines.py`): it authenticates the visitor, limits the
//! rate, expands MCP prompts, guards the reply and keeps the logs, for both engines alike. This
//! process runs the agent loop and reports what happened (`contract.rs`).

mod agent;
mod contract;
mod model;
mod names;
mod server;
mod sessions;
mod tools;

use std::net::SocketAddr;
use std::path::PathBuf;
use std::time::Duration;

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};

use crate::agent::Settings;
use crate::model::Provider;
use crate::server::AppState;

const DEFAULT_PORT: u16 = 8787;
const DEFAULT_GROQ_URL: &str = "https://api.groq.com/openai/v1";
const DEFAULT_MCP_URL: &str = "https://mcp.mcpokedex.com/mcp";
const DEFAULT_SESSIONS_DIR: &str = "data/sessions-rs";
const DEFAULT_SESSION_TTL_SECONDS: u64 = 24 * 60 * 60;

fn env(name: &str) -> Option<String> {
    std::env::var(name)
        .ok()
        .map(|value| value.trim().to_owned())
        .filter(|value| !value.is_empty())
}

fn port() -> u16 {
    env("AGENT_RS_PORT")
        .and_then(|port| port.parse().ok())
        .unwrap_or(DEFAULT_PORT)
}

/// `agent-rs --healthcheck`: exit 0 when the local server answers `/health` (the container's
/// health check; the runtime image has no curl).
async fn healthcheck() -> bool {
    let request = "GET /health HTTP/1.0\r\nHost: localhost\r\n\r\n";
    let check = async {
        let mut stream = TcpStream::connect(("127.0.0.1", port())).await.ok()?;
        stream.write_all(request.as_bytes()).await.ok()?;
        let mut response = String::new();
        stream.read_to_string(&mut response).await.ok()?;
        Some(response.starts_with("HTTP/1.0 200") || response.starts_with("HTTP/1.1 200"))
    };
    tokio::time::timeout(Duration::from_secs(5), check)
        .await
        .ok()
        .flatten()
        .unwrap_or(false)
}

#[tokio::main]
async fn main() {
    if std::env::args().any(|arg| arg == "--healthcheck") {
        std::process::exit(i32::from(!healthcheck().await));
    }
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info,strands=warn".into()),
        )
        .init();

    let Some(api_key) = env("GROQ_API_KEY") else {
        tracing::error!("GROQ_API_KEY is not set");
        std::process::exit(1);
    };
    let mcp_url = env("MCP_SERVER_URL").unwrap_or_else(|| DEFAULT_MCP_URL.to_owned());
    let shared_mcp = if env("AGENT_RS_MCP_SHARED").is_some_and(|value| matches!(value.as_str(), "1" | "true" | "yes")) {
        match agent::mcp_client(&mcp_url) {
            Ok(client) => {
                tracing::info!("AGENT_RS_MCP_SHARED: one MCP connection for every run");
                Some(client)
            }
            Err(error) => {
                tracing::error!("invalid MCP_SERVER_URL: {error}");
                std::process::exit(1);
            }
        }
    } else {
        None
    };
    let settings = Settings {
        provider: Provider {
            base_url: env("GROQ_BASE_URL").unwrap_or_else(|| DEFAULT_GROQ_URL.to_owned()),
            api_key,
        },
        mcp_url,
        sessions_dir: PathBuf::from(env("AGENT_RS_SESSIONS_DIR").unwrap_or_else(|| DEFAULT_SESSIONS_DIR.to_owned())),
        shared_mcp,
    };
    let ttl = Duration::from_secs(
        env("SESSION_TTL_SECONDS")
            .and_then(|ttl| ttl.parse().ok())
            .unwrap_or(DEFAULT_SESSION_TTL_SECONDS),
    );
    tokio::spawn(sessions::prune_periodically(settings.sessions_dir.clone(), ttl));

    let token = env("AGENT_RS_TOKEN");
    if token.is_none() {
        tracing::warn!("AGENT_RS_TOKEN is not set: /run accepts every caller that reaches this port");
    }
    let host = env("AGENT_RS_HOST").unwrap_or_else(|| "127.0.0.1".to_owned());
    let address: SocketAddr = match format!("{host}:{}", port()).parse() {
        Ok(address) => address,
        Err(error) => {
            tracing::error!("invalid AGENT_RS_HOST/AGENT_RS_PORT: {error}");
            std::process::exit(1);
        }
    };
    let listener = match TcpListener::bind(address).await {
        Ok(listener) => listener,
        Err(error) => {
            tracing::error!("cannot listen on {address}: {error}");
            std::process::exit(1);
        }
    };
    tracing::info!(
        "agent-rs {} on {address} (strands {}, strands-harness {})",
        server::VERSION,
        server::STRANDS_VERSION,
        server::STRANDS_HARNESS_VERSION
    );
    let app = server::router(AppState::new(settings, token));
    if let Err(error) = axum::serve(listener, app).with_graceful_shutdown(shutdown()).await {
        tracing::error!("server stopped: {error}");
        std::process::exit(1);
    }
}

async fn shutdown() {
    let mut terminate = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).ok();
    tokio::select! {
        _ = tokio::signal::ctrl_c() => {}
        _ = async {
            match terminate.as_mut() {
                Some(signal) => { signal.recv().await; }
                None => std::future::pending::<()>().await,
            }
        } => {}
    }
}
