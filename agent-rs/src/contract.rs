//! The internal contract between the FastAPI backend and this sidecar.
//!
//! This is not the public SSE contract of `/api/agent/run`: the backend translates these events
//! into it (`backend/engines.py`), so every public field keeps one implementation. Everything the
//! two engines must agree on (the system prompt, the model order, the reasoning effort per call
//! role, the name rules) arrives in the request, so Python stays the single source of truth.

use std::collections::HashMap;
use std::time::Instant;

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tokio::sync::mpsc::UnboundedSender;

/// One agent run: `POST /run`.
#[derive(Debug, Clone, Deserialize)]
pub struct RunRequest {
    /// What the agent reads: the user's text, or an expanded MCP prompt.
    pub input: String,
    /// The session id; the backend validated it (`^[a-z0-9-]{8,64}$`).
    pub conversation_id: String,
    pub system_prompt: String,
    /// Model ids as the Python engine names them (`groq/openai/gpt-oss-120b`), preferred first.
    pub models: Vec<String>,
    pub reasoning_effort: ReasoningEffort,
    /// The MCP tools the agent must expose, no more and no fewer.
    pub expected_tools: Vec<String>,
    /// Tools answered with a fixed line (an agent the Python engine has and this one does not).
    #[serde(default)]
    pub stub_tools: Vec<StubToolSpec>,
    /// Tool arguments that name Pokémon and are rewritten into PokeAPI slugs.
    #[serde(default)]
    pub name_args: Vec<String>,
    /// Species whose PokeAPI slug is one of their forms (`giratina` → `giratina-altered`).
    #[serde(default)]
    pub default_forms: HashMap<String, String>,
    /// Messages of history the conversation manager keeps.
    #[serde(default)]
    pub max_history_messages: Option<usize>,
}

/// Reasoning effort per call role (`routing` opens a turn, `final` follows tool results).
#[derive(Debug, Clone, Deserialize)]
pub struct ReasoningEffort {
    pub routing: String,
    #[serde(rename = "final")]
    pub final_: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct StubToolSpec {
    pub name: String,
    pub description: String,
    pub input_schema: Value,
    pub reply: String,
}

/// Token usage in the keys the Python engine reads from Strands.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Usage {
    pub input_tokens: u64,
    pub output_tokens: u64,
    pub total_tokens: u64,
    pub cache_read_input_tokens: u64,
}

impl From<&strands::Usage> for Usage {
    fn from(usage: &strands::Usage) -> Self {
        Self {
            input_tokens: usage.input_tokens,
            output_tokens: usage.output_tokens,
            total_tokens: usage.total_tokens,
            cache_read_input_tokens: usage.cache_read_input_tokens.unwrap_or(0),
        }
    }
}

/// A message flattened for the trace panel, as `providers._preview_messages` does.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct PreviewMessage {
    pub role: String,
    pub content: String,
}

/// What the sidecar streams back, one JSON object per SSE `data:` frame.
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Event {
    /// The agent is built: tools listed, session restored.
    Init {
        tool_names: Vec<String>,
        history_messages: usize,
        turn: u64,
    },
    LlmCall {
        model: String,
        call_role: &'static str,
        reasoning_effort: String,
        messages: Vec<PreviewMessage>,
    },
    ModelAttempt {
        model: String,
        status: &'static str,
        #[serde(skip_serializing_if = "Option::is_none")]
        error: Option<String>,
        #[serde(skip_serializing_if = "Option::is_none")]
        usage: Option<Usage>,
    },
    ToolCall {
        tool_id: String,
        tool: String,
        args: Value,
    },
    ToolResult {
        tool_id: String,
        tool: String,
        status: &'static str,
        text: String,
        /// The MCP `tools/call` result as the server sent it (`content`, `isError`,
        /// `structuredContent`); absent for tools that are not MCP tools.
        #[serde(skip_serializing_if = "Option::is_none")]
        raw: Option<Value>,
        duration_ms: f64,
    },
    Text {
        delta: String,
    },
    /// The run finished; always the last event of a successful run.
    Result {
        usage: Usage,
        history_messages: usize,
        /// What the conversation holds for the quality checks: the tool results and what the
        /// user wrote (`checks.evidence_from_messages`).
        evidence: Vec<String>,
    },
    /// The run failed; always the last event of a failed run.
    Error {
        message: String,
    },
}

#[derive(Serialize)]
struct Stamped<'a> {
    #[serde(flatten)]
    event: &'a Event,
    /// Milliseconds since the sidecar received the request.
    t_ms: u64,
}

/// Where a run's events go, stamped with the time they happened.
#[derive(Clone)]
pub struct Sink {
    tx: UnboundedSender<String>,
    start: Instant,
}

impl Sink {
    pub fn new(tx: UnboundedSender<String>) -> Self {
        Self {
            tx,
            start: Instant::now(),
        }
    }

    /// Queues `event`; `false` when nobody is reading any more (the client went away).
    pub fn send(&self, event: Event) -> bool {
        let t_ms = u64::try_from(self.start.elapsed().as_millis()).unwrap_or(u64::MAX);
        let stamped = Stamped { event: &event, t_ms };
        match serde_json::to_string(&stamped) {
            Ok(json) => self.tx.send(json).is_ok(),
            Err(error) => {
                tracing::error!("event not serializable: {error}");
                true
            }
        }
    }

    pub fn is_closed(&self) -> bool {
        self.tx.is_closed()
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn events_carry_their_type_and_a_timestamp() {
        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel();
        let sink = Sink::new(tx);
        assert!(sink.send(Event::Text { delta: "hola".into() }));
        let frame: Value = serde_json::from_str(&rx.try_recv().unwrap()).unwrap();
        assert_eq!(frame["type"], "text");
        assert_eq!(frame["delta"], "hola");
        assert!(frame["t_ms"].is_u64());
    }

    #[test]
    fn usage_uses_the_strands_keys() {
        let usage = Usage::from(&strands::Usage::new(10, 2, 12).with_cache_read_input_tokens(4));
        assert_eq!(
            serde_json::to_value(usage).unwrap(),
            json!({"inputTokens": 10, "outputTokens": 2, "totalTokens": 12, "cacheReadInputTokens": 4})
        );
    }

    #[test]
    fn a_closed_channel_reports_it() {
        let (tx, rx) = tokio::sync::mpsc::unbounded_channel();
        let sink = Sink::new(tx);
        drop(rx);
        assert!(sink.is_closed());
        assert!(!sink.send(Event::Text { delta: "x".into() }));
    }

    #[test]
    fn the_request_reads_final_effort() {
        let request: RunRequest = serde_json::from_value(json!({
            "input": "hola", "conversation_id": "abcdefgh", "system_prompt": "p",
            "models": ["groq/openai/gpt-oss-120b"],
            "reasoning_effort": {"routing": "low", "final": "medium"},
            "expected_tools": ["get_pokedex_entry"],
        }))
        .unwrap();
        assert_eq!(request.reasoning_effort.final_, "medium");
        assert!(request.stub_tools.is_empty());
    }
}
