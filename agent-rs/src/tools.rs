//! The agent's tools: the MCP server's, wrapped so the raw `tools/call` result survives, and
//! stubs for tools the Python engine has and this one does not.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};

use serde_json::{Value, json};
use strands::mcp::{McpCallToolOptions, McpTool};
use strands::tools::{Tool, ToolContext, ToolOutcome, ToolStream};
use strands::types::{ToolResultBlock, ToolResultContent, ToolSpec};

use crate::contract::StubToolSpec;

const NO_OUTPUT: &str = "Tool execution completed successfully with no output.";

/// Raw MCP results of a run by tool use id, for the `tool_result` events.
pub type RawResults = Arc<Mutex<HashMap<String, Value>>>;

/// An MCP tool that also keeps what the server answered.
///
/// The SDK's `McpTool` maps a result to its `content` and drops `structuredContent`, which the
/// chat's widgets are mounted with (`ui_resource.tool_result`).
pub struct RawMcpTool {
    inner: McpTool,
    raws: RawResults,
}

impl RawMcpTool {
    pub fn new(inner: McpTool, raws: RawResults) -> Self {
        Self { inner, raws }
    }
}

/// The parts of a `tools/call` result the backend forwards to a widget.
pub fn wire_result(raw: &Value) -> Value {
    let mut wire = json!({
        "content": raw.get("content").cloned().unwrap_or_else(|| json!([])),
        "isError": raw.get("isError").and_then(Value::as_bool).unwrap_or(false),
    });
    if let Some(structured) = raw.get("structuredContent").filter(|value| !value.is_null()) {
        wire["structuredContent"] = structured.clone();
    }
    wire
}

/// The tool result the model reads: text items as text, anything else as JSON.
pub fn result_block(tool_use_id: &str, raw: &Value) -> ToolResultBlock {
    let Some(items) = raw.get("content").and_then(Value::as_array) else {
        return ToolResultBlock::error(
            tool_use_id,
            vec![ToolResultContent::text(
                "Invalid tool result from MCP Client: missing content array",
            )],
        );
    };
    let mut content: Vec<ToolResultContent> = items
        .iter()
        .map(|item| match item.get("text").and_then(Value::as_str) {
            Some(text) if item.get("type").and_then(Value::as_str) == Some("text") => ToolResultContent::text(text),
            _ => ToolResultContent::json(item.clone()),
        })
        .collect();
    if content.is_empty() {
        content.push(ToolResultContent::text(NO_OUTPUT));
    }
    if raw.get("isError").and_then(Value::as_bool) == Some(true) {
        ToolResultBlock::error(tool_use_id, content)
    } else {
        ToolResultBlock::success(tool_use_id, content)
    }
}

impl Tool for RawMcpTool {
    fn name(&self) -> &str {
        self.inner.name()
    }

    fn description(&self) -> &str {
        self.inner.description()
    }

    fn tool_spec(&self) -> ToolSpec {
        self.inner.tool_spec()
    }

    fn stream(&self, context: ToolContext) -> ToolStream {
        let tool = self.inner.clone();
        let raws = self.raws.clone();
        ToolStream::from_future(async move {
            let tool_use_id = context.tool_use().tool_use_id.clone();
            let options = McpCallToolOptions {
                cancel_signal: Some(context.cancel_signal().clone()),
                ..McpCallToolOptions::default()
            };
            let result = tool
                .mcp_client()
                .call_tool(&tool, context.tool_use().input.clone(), options)
                .await;
            ToolOutcome::Result(match result {
                Ok(raw) => {
                    let block = result_block(&tool_use_id, &raw);
                    if let Ok(mut raws) = raws.lock() {
                        raws.insert(tool_use_id, wire_result(&raw));
                    }
                    block
                }
                Err(error) => ToolResultBlock::error(tool_use_id, vec![ToolResultContent::text(error.to_string())]),
            })
        })
    }
}

/// A tool that answers one fixed line.
pub struct StubTool {
    spec: ToolSpec,
    reply: String,
}

impl StubTool {
    pub fn new(stub: &StubToolSpec) -> Self {
        Self {
            spec: ToolSpec::new(stub.name.clone(), stub.description.clone())
                .with_input_schema(stub.input_schema.clone()),
            reply: stub.reply.clone(),
        }
    }
}

impl Tool for StubTool {
    fn name(&self) -> &str {
        &self.spec.name
    }

    fn description(&self) -> &str {
        &self.spec.description
    }

    fn tool_spec(&self) -> ToolSpec {
        self.spec.clone()
    }

    fn stream(&self, context: ToolContext) -> ToolStream {
        let tool_use_id = context.tool_use().tool_use_id.clone();
        ToolStream::ready(ToolOutcome::Result(ToolResultBlock::success(
            tool_use_id,
            vec![ToolResultContent::text(self.reply.clone())],
        )))
    }
}

/// The text of a tool result as the Python engine extracts it (`_extract_result_text`).
pub fn result_text(result: &ToolResultBlock) -> String {
    let parts: Vec<String> = result
        .content
        .iter()
        .map(|content| match content {
            ToolResultContent::Text(text) => text.text.clone(),
            ToolResultContent::Json(json) => json.json.to_string(),
            _ => String::new(),
        })
        .collect();
    parts.join(" ")
}

#[cfg(test)]
mod tests {
    use strands::types::ToolResultStatus;

    use super::*;

    #[test]
    fn the_wire_result_keeps_the_structured_content() {
        let raw = json!({
            "content": [{"type": "text", "text": "{\"id\": 25}"}],
            "structuredContent": {"id": 25},
            "_meta": {"x": 1},
        });
        assert_eq!(
            wire_result(&raw),
            json!({
                "content": [{"type": "text", "text": "{\"id\": 25}"}],
                "isError": false,
                "structuredContent": {"id": 25},
            })
        );
    }

    #[test]
    fn a_result_without_structured_content_has_no_such_key() {
        let wire = wire_result(&json!({"content": [], "isError": true, "structuredContent": null}));
        assert_eq!(wire, json!({"content": [], "isError": true}));
    }

    #[test]
    fn the_block_carries_text_and_the_error_status() {
        let ok = result_block("t1", &json!({"content": [{"type": "text", "text": "hola"}]}));
        assert_eq!(ok.status, ToolResultStatus::Success);
        assert_eq!(result_text(&ok), "hola");

        let failed = result_block(
            "t1",
            &json!({"content": [{"type": "text", "text": "no existe"}], "isError": true}),
        );
        assert_eq!(failed.status, ToolResultStatus::Error);

        let empty = result_block("t1", &json!({"content": []}));
        assert_eq!(result_text(&empty), NO_OUTPUT);

        let invalid = result_block("t1", &json!({}));
        assert_eq!(invalid.status, ToolResultStatus::Error);
    }
}
