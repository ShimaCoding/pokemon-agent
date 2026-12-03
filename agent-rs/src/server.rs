//! The HTTP surface: `GET /health` and `POST /run`.

use std::collections::HashMap;
use std::convert::Infallible;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::extract::State;
use axum::http::{HeaderMap, StatusCode};
use axum::response::sse::{Event as SseEvent, KeepAlive, Sse};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use futures::StreamExt;
use serde_json::json;
use subtle::ConstantTimeEq;
use tokio::sync::Mutex as AsyncMutex;
use tokio::sync::mpsc::unbounded_channel;
use tokio_stream::wrappers::UnboundedReceiverStream;

use crate::agent::{self, Settings};
use crate::contract::{Event, RunRequest, Sink};

pub const VERSION: &str = env!("CARGO_PKG_VERSION");
pub const STRANDS_VERSION: &str = env!("STRANDS_VERSION");
pub const STRANDS_HARNESS_VERSION: &str = env!("STRANDS_HARNESS_VERSION");
/// The header the backend authenticates with.
pub const TOKEN_HEADER: &str = "x-agent-rs-token";
/// A run that takes longer is reported as failed; the backend's own limit is a little longer.
const RUN_TIMEOUT: Duration = Duration::from_secs(150);
/// Comment frames while the model or a tool is silent, so the backend can tell a slow run from
/// a dead sidecar.
const HEARTBEAT: Duration = Duration::from_secs(5);

type ConversationLocks = Arc<Mutex<HashMap<String, Arc<AsyncMutex<()>>>>>;

#[derive(Clone)]
pub struct AppState {
    settings: Arc<Settings>,
    token: Option<Arc<str>>,
    locks: ConversationLocks,
}

impl AppState {
    pub fn new(settings: Settings, token: Option<String>) -> Self {
        Self {
            settings: Arc::new(settings),
            token: token.map(Arc::from),
            locks: ConversationLocks::default(),
        }
    }
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/health", get(health))
        .route("/run", post(run))
        .with_state(state)
}

async fn health() -> Json<serde_json::Value> {
    Json(json!({
        "status": "ok",
        "engine": "rust",
        "version": VERSION,
        "sdk": {"strands": STRANDS_VERSION, "strands-harness": STRANDS_HARNESS_VERSION},
    }))
}

fn authorized(state: &AppState, headers: &HeaderMap) -> bool {
    let Some(expected) = &state.token else {
        return true;
    };
    headers
        .get(TOKEN_HEADER)
        .is_some_and(|sent| bool::from(sent.as_bytes().ct_eq(expected.as_bytes())))
}

/// The id names a directory of the session store, so it is checked here too.
pub fn valid_conversation_id(id: &str) -> bool {
    (8..=64).contains(&id.len())
        && id
            .bytes()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-')
}

fn conversation_lock(locks: &ConversationLocks, id: &str) -> Arc<AsyncMutex<()>> {
    let mut locks = locks.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    // Locks nobody holds or waits for are dropped, so the map stays as small as the traffic.
    locks.retain(|_, lock| Arc::strong_count(lock) > 1);
    locks.entry(id.to_owned()).or_default().clone()
}

async fn run(State(state): State<AppState>, headers: HeaderMap, Json(request): Json<RunRequest>) -> Response {
    if !authorized(&state, &headers) {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    if !valid_conversation_id(&request.conversation_id) || request.models.is_empty() {
        return StatusCode::UNPROCESSABLE_ENTITY.into_response();
    }

    let (tx, rx) = unbounded_channel();
    let sink = Sink::new(tx);
    let lock = conversation_lock(&state.locks, &request.conversation_id);
    let settings = state.settings.clone();
    // The run is its own task: when the reader goes away the agent still stops in order
    // (`agent::drive` cancels it) instead of being dropped in the middle of a tool call.
    tokio::spawn(async move {
        let _turn = lock.lock().await;
        let outcome = tokio::time::timeout(RUN_TIMEOUT, agent::run(&request, &settings, &sink)).await;
        let failure = match outcome {
            Ok(Ok(())) => return,
            Ok(Err(error)) => error.to_string(),
            Err(_) => format!("run exceeded {} s", RUN_TIMEOUT.as_secs()),
        };
        tracing::error!(conversation = %request.conversation_id, "run failed: {failure}");
        sink.send(Event::Error { message: failure });
    });

    let frames = UnboundedReceiverStream::new(rx).map(|json| Ok::<_, Infallible>(SseEvent::default().data(json)));
    Sse::new(frames)
        .keep_alive(KeepAlive::new().interval(HEARTBEAT).text("ping"))
        .into_response()
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;

    use axum::http::HeaderValue;

    use super::*;
    use crate::model::Provider;

    fn state(token: Option<&str>) -> AppState {
        AppState::new(
            Settings {
                provider: Provider {
                    base_url: "http://127.0.0.1:9".into(),
                    api_key: "k".into(),
                },
                mcp_url: "http://127.0.0.1:9/mcp".into(),
                sessions_dir: PathBuf::from("unused"),
                shared_mcp: None,
            },
            token.map(str::to_owned),
        )
    }

    #[test]
    fn a_configured_token_is_required() {
        let state = state(Some("s3cret"));
        let mut headers = HeaderMap::new();
        assert!(!authorized(&state, &headers));
        headers.insert(TOKEN_HEADER, HeaderValue::from_static("wrong"));
        assert!(!authorized(&state, &headers));
        headers.insert(TOKEN_HEADER, HeaderValue::from_static("s3cret"));
        assert!(authorized(&state, &headers));
    }

    #[test]
    fn without_a_token_every_caller_is_accepted() {
        assert!(authorized(&state(None), &HeaderMap::new()));
    }

    #[test]
    fn conversation_ids_cannot_leave_the_session_store() {
        assert!(valid_conversation_id("3f2a9c1e-77aa-4b0e-9a51-0c2d4e6f8a10"));
        assert!(!valid_conversation_id("short"));
        assert!(!valid_conversation_id("../../etc/passwd"));
        assert!(!valid_conversation_id("ABCDEFGH"));
        assert!(!valid_conversation_id(&"a".repeat(65)));
    }

    #[test]
    fn one_lock_per_conversation_and_idle_ones_are_dropped() {
        let locks = ConversationLocks::default();
        let first = conversation_lock(&locks, "conversation-a");
        let again = conversation_lock(&locks, "conversation-a");
        assert!(Arc::ptr_eq(&first, &again));
        drop((first, again));
        let _other = conversation_lock(&locks, "conversation-b");
        assert_eq!(locks.lock().unwrap().len(), 1);
    }

    #[test]
    fn the_sdk_versions_are_the_locked_ones() {
        let manifest = include_str!("../Cargo.toml");
        for (package, version) in [
            ("strands", STRANDS_VERSION),
            ("strands-harness", STRANDS_HARNESS_VERSION),
        ] {
            assert!(
                manifest.contains(&format!("{package} = {{ version = \"={version}\"")),
                "{package} {version} is not the pinned version"
            );
        }
    }
}
