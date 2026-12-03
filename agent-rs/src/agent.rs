//! Dexter on the Strands Rust harness: one agent per request, as the Python engine builds it.
//!
//! Everything unsafe for a public site is off (no built-in tools or plugins, no long-term
//! memory, no background tasks, no skills): the agent exposes the MCP server's tools plus the
//! stubs the request names, and refuses to run with any other set.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::error::Error as StdError;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::Instant;

use futures::StreamExt;
use strands::conversation_manager::{SlidingWindowConversationManager, SlidingWindowConversationManagerConfig};
use strands::hooks::{AfterModelCallEvent, BeforeToolCallEvent};
use strands::mcp::{McpClient, McpClientConfig};
use strands::tools::Tool;
use strands::types::{ContentBlock, Message, Role, ToolResultContent, ToolResultStatus};
use strands::{Agent, AgentStreamEvent, CancelOptions};
use strands_harness::{
    BuiltinPluginName, BuiltinToolName, ContextManagerOption, HarnessAgentOptions, SessionConfig, create_harness,
};

use crate::contract::{Event, RunRequest, Sink, Usage};
use crate::model::{Provider, build_router};
use crate::names;
use crate::tools::{RawMcpTool, RawResults, StubTool, result_text};

/// Messages of history kept when the request does not say.
const DEFAULT_HISTORY_MESSAGES: usize = 24;
/// Retries of a model call Groq rejected because the model mangled a tool call.
const MAX_MALFORMED_RETRIES: u32 = 2;
/// The agent state key of the turn counter, the Python engine's name for it.
const TURN_KEY: &str = "mcpokedex_turn";

pub type BoxError = Box<dyn StdError + Send + Sync>;

/// What the process is configured with (its own env, never the request).
#[derive(Clone)]
pub struct Settings {
    pub provider: Provider,
    pub mcp_url: String,
    pub sessions_dir: PathBuf,
    /// One MCP connection for every run (`AGENT_RS_MCP_SHARED`). Off by default: each run then
    /// connects and disconnects, as the Python engine does, so the two are compared alike.
    pub shared_mcp: Option<McpClient>,
}

impl Settings {
    /// The MCP client of one run, and whether the run owns it (and must disconnect it).
    fn mcp_client(&self) -> Result<(McpClient, bool), BoxError> {
        match &self.shared_mcp {
            Some(client) => Ok((client.clone(), false)),
            None => Ok((mcp_client(&self.mcp_url)?, true)),
        }
    }
}

pub fn mcp_client(url: &str) -> strands::Result<McpClient> {
    McpClient::new(McpClientConfig::builder().url(url).build())
}

fn error_chain(error: &(dyn StdError + 'static)) -> String {
    let mut text = error.to_string();
    let mut source = error.source();
    while let Some(cause) = source {
        text.push_str(": ");
        text.push_str(&cause.to_string());
        source = cause.source();
    }
    text
}

/// Groq's rejection of a tool call the model mangled (`providers.RetryMalformedToolCalls`).
pub fn is_malformed_tool_call(error_text: &str) -> bool {
    error_text.contains("tool_use_failed") || error_text.contains("Tool call validation failed")
}

/// The tool names an agent must have: the MCP tools and the stubs, nothing else.
fn expected_names(request: &RunRequest) -> BTreeSet<String> {
    request
        .expected_tools
        .iter()
        .cloned()
        .chain(request.stub_tools.iter().map(|stub| stub.name.clone()))
        .collect()
}

fn same_tools(
    found: impl IntoIterator<Item = String>,
    expected: &BTreeSet<String>,
    what: &str,
) -> Result<(), BoxError> {
    let found: BTreeSet<String> = found.into_iter().collect();
    if &found == expected {
        return Ok(());
    }
    Err(format!("{what}: expected tools {expected:?}, found {found:?}").into())
}

async fn build_agent(
    request: &RunRequest,
    settings: &Settings,
    sink: &Sink,
    mcp: &McpClient,
    raws: &RawResults,
) -> Result<Agent, BoxError> {
    let started = Instant::now();
    let listed = match mcp.list_tools().await {
        Ok(listed) => listed,
        // A shared connection the server dropped (a redeploy): connect again, once.
        Err(error) if settings.shared_mcp.is_some() => {
            tracing::warn!("MCP list failed, reconnecting: {error}");
            mcp.connect(true).await?;
            mcp.list_tools().await?
        }
        Err(error) => return Err(error.into()),
    };
    let mcp_ms = started.elapsed().as_millis();
    let mcp_names: BTreeSet<String> = request.expected_tools.iter().cloned().collect();
    same_tools(
        listed.iter().map(|tool| tool.name().to_owned()),
        &mcp_names,
        "MCP server",
    )?;

    let mut tools: Vec<Arc<dyn Tool>> = listed
        .into_iter()
        .map(|tool| Arc::new(RawMcpTool::new(tool, raws.clone())) as Arc<dyn Tool>)
        .collect();
    tools.extend(
        request
            .stub_tools
            .iter()
            .map(|stub| Arc::new(StubTool::new(stub)) as Arc<dyn Tool>),
    );

    let router = build_router(&request.models, &settings.provider, &request.reasoning_effort, sink)?;
    let window = SlidingWindowConversationManager::new(
        SlidingWindowConversationManagerConfig::builder()
            .window_size(request.max_history_messages.unwrap_or(DEFAULT_HISTORY_MESSAGES))
            .build(),
    )?;
    let options = HarnessAgentOptions::builder()
        .tools(tools)
        .model(router)
        .system_prompt(request.system_prompt.clone())
        .builtin_tools(Vec::<BuiltinToolName>::new())
        .builtin_plugins(Vec::<BuiltinPluginName>::new())
        .background_tasks(false)
        .caching(false)
        .context_manager(ContextManagerOption::Disabled)
        .skills(false)
        .memory(false)
        .session(
            SessionConfig::builder()
                .id(request.conversation_id.clone())
                .dir(settings.sessions_dir.clone())
                .build(),
        )
        .conversation_manager(Arc::new(window))
        // The router fails over to the next model at once; a backoff on the first would stall the turn.
        .retry_strategy(Vec::new())
        .printer(false)
        .name("dexter")
        .build();
    let mut agent = create_harness(options).await?;
    agent.initialize().await?;
    // The session restore brings back the prompt the conversation started with; the one in the
    // request is the current one (`backend.agent.create_agent` re-applies it the same way).
    agent.set_system_prompt(Some(request.system_prompt.clone().into()));
    tracing::info!(mcp_ms, total_ms = started.elapsed().as_millis(), "agent built");
    same_tools(
        agent.tools().iter().map(|tool| tool.name().to_owned()),
        &expected_names(request),
        "agent",
    )?;

    let name_args: HashSet<String> = request.name_args.iter().cloned().collect();
    let default_forms: HashMap<String, String> = request.default_forms.clone();
    let rewritten: HashSet<String> = request.expected_tools.iter().cloned().collect();
    agent.add_hook(move |event: &mut BeforeToolCallEvent| {
        if rewritten.contains(&event.tool_use().name) {
            names::normalize_input(&mut event.tool_use_mut().input, &name_args, &default_forms);
        }
    });

    let retries = Arc::new(AtomicU32::new(0));
    agent.add_hook(move |event: &mut AfterModelCallEvent<'_>| {
        if event.retry() {
            return;
        }
        let malformed = event
            .error()
            .is_some_and(|error| is_malformed_tool_call(&error_chain(error)));
        if malformed && retries.fetch_add(1, Ordering::SeqCst) < MAX_MALFORMED_RETRIES {
            tracing::warn!("model mangled a tool call, retrying");
            event.set_retry(true);
        }
    });
    Ok(agent)
}

fn next_turn(agent: &Agent) -> u64 {
    let turn = agent.app_state().get::<u64>(TURN_KEY).ok().flatten().unwrap_or(0) + 1;
    if let Err(error) = agent.app_state().set(TURN_KEY, turn) {
        tracing::warn!("turn counter not stored: {error}");
    }
    turn
}

/// Streams one turn into `sink`; the usage of the whole run when it finished.
async fn drive(agent: &mut Agent, input: &str, sink: &Sink, raws: &RawResults) -> Result<Usage, BoxError> {
    let cancel = agent.cancel_handle();
    let mut cancelled = false;
    let mut started: HashMap<String, Instant> = HashMap::new();
    let mut usage = Usage::default();
    let mut stream = agent.stream(input);
    while let Some(event) = stream.next().await {
        match event? {
            AgentStreamEvent::ModelStreamUpdate(update) => {
                if let Some(delta) = update.text_delta() {
                    sink.send(Event::Text {
                        delta: delta.to_owned(),
                    });
                }
            }
            AgentStreamEvent::BeforeToolCall(call) => {
                started.insert(call.tool_use.tool_use_id.clone(), Instant::now());
                sink.send(Event::ToolCall {
                    tool_id: call.tool_use.tool_use_id,
                    tool: call.tool_use.name,
                    args: call.tool_use.input,
                });
            }
            AgentStreamEvent::AfterToolCall(call) => {
                let tool_id = call.tool_use.tool_use_id;
                let duration_ms = started
                    .remove(&tool_id)
                    .map_or(0.0, |start| start.elapsed().as_secs_f64() * 1000.0);
                let raw = raws.lock().ok().and_then(|mut raws| raws.remove(&tool_id));
                let failed = call.result.status == ToolResultStatus::Error;
                sink.send(Event::ToolResult {
                    tool_id,
                    tool: call.tool_use.name,
                    status: if failed { "error" } else { "success" },
                    text: result_text(&call.result),
                    raw,
                    duration_ms: (duration_ms * 100.0).round() / 100.0,
                });
            }
            AgentStreamEvent::AgentResult(result) => {
                if let Some(metrics) = result.metrics() {
                    usage = Usage::from(&metrics.accumulated_usage);
                }
            }
            _ => {}
        }
        // The reader is gone (the browser closed the chat): stop the agent in order, so the
        // history it saves has no tool call left without its result.
        if sink.is_closed() && !cancelled {
            cancelled = true;
            cancel.cancel(CancelOptions::default());
        }
    }
    Ok(usage)
}

/// The tool results and user texts of `messages`, as `checks.evidence_from_messages` reads them.
pub fn evidence(messages: &[Message]) -> Vec<String> {
    let mut texts = Vec::new();
    for message in messages {
        for block in &message.content {
            match block {
                ContentBlock::ToolResult(result) => {
                    texts.extend(result.content.iter().filter_map(|content| match content {
                        ToolResultContent::Text(text) => Some(text.text.clone()),
                        _ => None,
                    }));
                }
                ContentBlock::Text(text) if message.role == Role::User => texts.push(text.text.clone()),
                _ => {}
            }
        }
    }
    texts
}

/// Runs one turn of the conversation and reports it to `sink`, ending with `result`.
pub async fn run(request: &RunRequest, settings: &Settings, sink: &Sink) -> Result<(), BoxError> {
    let raws = RawResults::default();
    let (mcp, owned) = settings.mcp_client()?;
    let built = build_agent(request, settings, sink, &mcp, &raws).await;
    let mut agent = match built {
        Ok(agent) => agent,
        Err(error) => {
            if owned {
                let _ = mcp.disconnect().await;
            }
            return Err(error);
        }
    };

    let history_before = agent.messages().len();
    let turn = next_turn(&agent);
    sink.send(Event::Init {
        tool_names: agent.tools().iter().map(|tool| tool.name().to_owned()).collect(),
        history_messages: history_before,
        turn,
    });

    let outcome = drive(&mut agent, &request.input, sink, &raws).await;
    // The answer is complete: report it before the cleanup, which the reader need not wait for
    // (the Python engine also sends `done` first and closes its MCP connection afterwards).
    if let Ok(usage) = &outcome {
        sink.send(Event::Result {
            usage: usage.clone(),
            history_messages: agent.messages().len(),
            evidence: evidence(agent.messages()),
        });
    }
    if let Err(error) = agent.shutdown().await {
        tracing::warn!("agent shutdown failed: {error}");
    }
    if owned && let Err(error) = mcp.disconnect().await {
        tracing::warn!("MCP disconnect failed: {error}");
    }
    outcome.map(|_| ())
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn request() -> RunRequest {
        serde_json::from_value(json!({
            "input": "hola", "conversation_id": "abcdefgh", "system_prompt": "p",
            "models": ["groq/openai/gpt-oss-120b"],
            "reasoning_effort": {"routing": "low", "final": "medium"},
            "expected_tools": ["get_pokedex_entry", "search_pokemon"],
            "stub_tools": [{"name": "bill", "description": "d", "input_schema": {"type": "object"}, "reply": "r"}],
        }))
        .unwrap()
    }

    #[test]
    fn the_agent_must_expose_the_mcp_tools_and_the_stubs() {
        let expected = expected_names(&request());
        let names = |names: &[&str]| names.iter().map(|name| (*name).to_owned()).collect::<Vec<_>>();
        assert!(
            same_tools(
                names(&["bill", "search_pokemon", "get_pokedex_entry"]),
                &expected,
                "agent"
            )
            .is_ok()
        );
        assert!(same_tools(names(&["search_pokemon", "get_pokedex_entry"]), &expected, "agent").is_err());
        let extra = same_tools(
            names(&["bill", "search_pokemon", "get_pokedex_entry", "shell"]),
            &expected,
            "agent",
        );
        assert!(extra.unwrap_err().to_string().contains("shell"));
    }

    #[test]
    fn evidence_is_tool_results_and_user_text() {
        use strands::types::{ToolResultBlock, ToolUseBlock};
        let messages = [
            Message::user("háblame de pikachu"),
            Message::new(
                Role::Assistant,
                vec![ContentBlock::ToolUse(ToolUseBlock::new(
                    "get_pokedex_entry",
                    "t1",
                    json!({}),
                ))],
            ),
            Message::new(
                Role::User,
                vec![ContentBlock::ToolResult(ToolResultBlock::success(
                    "t1",
                    vec![ToolResultContent::text("{\"id\": 25}")],
                ))],
            ),
            Message::assistant("PIKACHU. El Pokémon Ratón."),
        ];
        assert_eq!(evidence(&messages), ["háblame de pikachu", "{\"id\": 25}"]);
    }

    #[test]
    fn groq_tool_call_rejections_are_recognized() {
        assert!(is_malformed_tool_call("400 tool_use_failed: Failed to call a function"));
        assert!(is_malformed_tool_call("Tool call validation failed: unknown tool"));
        assert!(!is_malformed_tool_call("429 rate limit reached"));
    }
}
