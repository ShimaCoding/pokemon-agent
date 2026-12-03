//! The model stack: Groq through the SDK's OpenAI provider (Chat Completions), one traced model
//! per candidate, behind a `ModelRouter` that fails over in the order the request gives.
//!
//! `TracedModel` is the Rust twin of `providers.TracedLiteLLMModel`: it reports every attempt
//! (`llm_call` before the request, `model_attempt` after it) and picks the reasoning effort from
//! the call's role, which is a pure function of the messages.

use futures::StreamExt;
use serde_json::json;
use strands::models::openai::{OpenAIApi, OpenAIClientConfig, OpenAIModel};
use strands::models::routing::{ModelRouter, ModelRouterOptions, RoutingCandidate, RoutingCandidateOptions};
use strands::models::{BaseModelConfig, BoxStream, Model, ModelInfo, ModelRequest};
use strands::types::{ContentBlock, Message, Role, ToolResultContent};
use strands::{ModelStreamEvent, async_trait};

use crate::contract::{Event, PreviewMessage, ReasoningEffort, Sink, Usage};

/// Per-message cap of the trace preview, as in `providers._preview_messages`.
const PREVIEW_CHARS: usize = 800;
/// Cap of a failed attempt's error text.
const ERROR_CHARS: usize = 120;
/// The Python engine names its models through LiteLLM; Groq's own API has no such prefix.
const LITELLM_PREFIX: &str = "groq/";

/// Where the Groq API is and the key to use it.
#[derive(Debug, Clone)]
pub struct Provider {
    pub base_url: String,
    pub api_key: String,
}

/// `"routing"` when the call opens a turn (the last message is the user's text), else `"final"`.
pub fn call_role(messages: &[Message]) -> &'static str {
    let Some(last) = messages.last() else {
        return "routing";
    };
    if last.role != Role::User {
        return "final";
    }
    let after_tools = last
        .content
        .iter()
        .any(|block| matches!(block, ContentBlock::ToolResult(_)));
    if after_tools { "final" } else { "routing" }
}

fn truncate_chars(text: &str, limit: usize) -> Option<String> {
    text.char_indices().nth(limit).map(|(end, _)| text[..end].to_owned())
}

/// Messages flattened to `{role, content}` strings for the trace panel.
pub fn preview_messages(messages: &[Message]) -> Vec<PreviewMessage> {
    messages
        .iter()
        .map(|message| {
            let parts: Vec<String> = message
                .content
                .iter()
                .filter_map(|block| match block {
                    ContentBlock::Text(text) => Some(text.text.clone()),
                    ContentBlock::ToolUse(tool_use) => Some(format!("[toolUse {}({})]", tool_use.name, tool_use.input)),
                    ContentBlock::ToolResult(result) => {
                        let texts: Vec<&str> = result
                            .content
                            .iter()
                            .map(|content| match content {
                                ToolResultContent::Text(text) => text.text.as_str(),
                                _ => "",
                            })
                            .collect();
                        Some(format!("[toolResult {}]", texts.join(" ")))
                    }
                    _ => None,
                })
                .collect();
            let content = parts.join("\n");
            let content = match truncate_chars(&content, PREVIEW_CHARS) {
                Some(cut) => format!("{cut}…[truncated]"),
                None => content,
            };
            let role = if message.role == Role::User {
                "user"
            } else {
                "assistant"
            };
            PreviewMessage {
                role: role.to_owned(),
                content,
            }
        })
        .collect()
}

/// One candidate: the same Groq model at the two reasoning efforts, traced.
pub struct TracedModel {
    /// The id as the Python engine reports it (`groq/openai/gpt-oss-120b`).
    label: String,
    routing: OpenAIModel,
    final_: OpenAIModel,
    effort: ReasoningEffort,
    sink: Sink,
}

impl TracedModel {
    pub fn new(label: &str, provider: &Provider, effort: &ReasoningEffort, sink: Sink) -> strands::Result<Self> {
        let model_id = label.strip_prefix(LITELLM_PREFIX).unwrap_or(label);
        let build = |effort: &str| {
            OpenAIModel::builder()
                .api(OpenAIApi::Chat)
                .model_id(model_id)
                .api_key(provider.api_key.clone())
                .client_config(
                    OpenAIClientConfig::builder()
                        .base_url(provider.base_url.clone())
                        // The router fails over at once; a retry here would hide the attempt.
                        .max_retries(0)
                        .build(),
                )
                .params(json!({"reasoning_effort": effort}))
                .build()
        };
        Ok(Self {
            label: label.to_owned(),
            routing: build(&effort.routing)?,
            final_: build(&effort.final_)?,
            effort: effort.clone(),
            sink,
        })
    }
}

#[async_trait]
impl Model for TracedModel {
    fn stream(&self, request: ModelRequest) -> BoxStream<'static, strands::Result<ModelStreamEvent>> {
        let role = call_role(&request.messages);
        let (inner, effort) = if role == "routing" {
            (&self.routing, &self.effort.routing)
        } else {
            (&self.final_, &self.effort.final_)
        };
        self.sink.send(Event::LlmCall {
            model: self.label.clone(),
            call_role: role,
            reasoning_effort: effort.clone(),
            messages: preview_messages(&request.messages),
        });
        tracing::info!(model = %self.label, role, effort = %effort, "model call");
        let mut events = inner.stream(request);
        let sink = self.sink.clone();
        let label = self.label.clone();
        Box::pin(async_stream::stream! {
            let mut usage = None;
            let mut failed = false;
            while let Some(item) = events.next().await {
                match &item {
                    Ok(ModelStreamEvent::Metadata(metadata)) => {
                        if let Some(reported) = &metadata.usage {
                            usage = Some(Usage::from(reported));
                        }
                    }
                    Err(error) => {
                        failed = true;
                        let text = error.to_string();
                        tracing::warn!(model = %label, "model call failed: {text}");
                        sink.send(Event::ModelAttempt {
                            model: label.clone(),
                            status: "failed",
                            error: Some(truncate_chars(&text, ERROR_CHARS).unwrap_or(text)),
                            usage: None,
                        });
                    }
                    Ok(_) => {}
                }
                yield item;
            }
            if !failed {
                sink.send(Event::ModelAttempt {
                    model: label.clone(),
                    status: "success",
                    error: None,
                    usage,
                });
            }
        })
    }

    fn get_config(&self) -> BaseModelConfig {
        self.routing.get_config()
    }

    fn update_config(&self, config: BaseModelConfig) -> strands::Result<()> {
        self.routing.update_config(config.clone())?;
        self.final_.update_config(config)
    }

    fn model_info(&self) -> ModelInfo {
        self.routing.model_info()
    }
}

/// The router over `models`, preferred first, with the SDK's fallback strategy.
pub fn build_router(
    models: &[String],
    provider: &Provider,
    effort: &ReasoningEffort,
    sink: &Sink,
) -> strands::Result<ModelRouter> {
    let candidates = models
        .iter()
        .map(|label| {
            let model = TracedModel::new(label, provider, effort, sink.clone())?;
            Ok(RoutingCandidate::new(
                RoutingCandidateOptions::builder().model(model).name(label).build(),
            ))
        })
        .collect::<strands::Result<Vec<_>>>()?;
    ModelRouter::new(candidates, ModelRouterOptions::default())
}

#[cfg(test)]
mod tests {
    use serde_json::json;
    use strands::types::{ToolResultBlock, ToolUseBlock};

    use super::*;

    fn tool_result_message() -> Message {
        Message::new(
            Role::User,
            vec![ContentBlock::ToolResult(ToolResultBlock::success(
                "t1",
                vec![ToolResultContent::text("{\"id\": 25}")],
            ))],
        )
    }

    #[test]
    fn a_call_that_opens_a_turn_is_routing() {
        assert_eq!(call_role(&[]), "routing");
        assert_eq!(call_role(&[Message::user("hola")]), "routing");
    }

    #[test]
    fn a_call_after_tool_results_is_final() {
        assert_eq!(call_role(&[Message::user("hola"), tool_result_message()]), "final");
        assert_eq!(
            call_role(&[Message::user("hola"), Message::assistant("qué tal")]),
            "final"
        );
    }

    #[test]
    fn the_preview_flattens_tool_blocks_and_cuts_long_text() {
        let call = Message::new(
            Role::Assistant,
            vec![ContentBlock::ToolUse(ToolUseBlock::new(
                "get_pokedex_entry",
                "t1",
                json!({"pokemon": "pikachu"}),
            ))],
        );
        let long = Message::user("ñ".repeat(PREVIEW_CHARS + 5));
        let preview = preview_messages(&[call, tool_result_message(), long]);
        assert_eq!(preview[0].role, "assistant");
        assert_eq!(
            preview[0].content,
            "[toolUse get_pokedex_entry({\"pokemon\":\"pikachu\"})]"
        );
        assert_eq!(preview[1].content, "[toolResult {\"id\": 25}]");
        assert_eq!(
            preview[2].content.chars().count(),
            PREVIEW_CHARS + "…[truncated]".chars().count()
        );
    }
}
