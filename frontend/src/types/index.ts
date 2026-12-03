// ── SSE events (see backend/main.py::_sse_generator) ─────────────

export interface StartEvent {
  type: 'start'
  provider: string
  conversation_id: string
}

export interface AgentInitEvent {
  type: 'agent_init'
  mcp_tools_count: number
  tool_names: string[]
  skill_loaded: string | null
  system_prompt_preview: string | null
  history_messages: number
  // 1-based turn of the conversation (#18); missing in traces saved before it.
  turn?: number
  timestamp_ms: number
}

export interface LlmCallEvent {
  type: 'llm_call'
  call_index: number
  model: string
  timestamp_ms: number
  messages: Array<{ role: string; content: string }>
  /** routing: opens the turn (picks a tool or answers directly); final: after tool results. */
  call_role?: 'routing' | 'final'
  reasoning_effort?: string
  /** The sub-agent that made the call (an agent used as a tool, e.g. `bill`); absent = Dexter. */
  agent?: string
}

export interface ModelAttemptEvent {
  type: 'model_attempt'
  model: string
  status: 'success' | 'failed'
  timestamp_ms: number
  error?: string
  agent?: string
}

export interface ToolCallEvent {
  type: 'tool_call'
  index: number
  tool_id: string
  tool: string
  args: Record<string, unknown>
  timestamp_ms: number
  /** The sub-agent that called the tool; absent = Dexter. */
  agent?: string
}

export interface ToolResultEvent {
  type: 'tool_result'
  index: number
  tool_id: string
  tool: string
  result: string
  timestamp_ms: number
  /** Served from the agent's tool cache, without calling the MCP server. */
  cached?: boolean
  duration_ms?: number | null
  /** Missing in traces saved before the backend sent it. */
  status?: 'success' | 'error'
  /** A guard cancelled the call before it ran; `result` is the reason. */
  cancelled?: boolean
  agent?: string
}

/** MCP `CallToolResult` wire shape, as handed to widgets. */
export interface CallToolResult {
  content: Array<{ type: 'text'; text: string }>
  structuredContent?: Record<string, unknown>
  isError?: boolean
}

export interface UiResourceEvent {
  type: 'ui_resource'
  index: number
  tool_id: string
  tool: string
  resource_uri: string
  tool_input: Record<string, unknown>
  tool_result: CallToolResult
  timestamp_ms: number
}

export interface TextEvent {
  type: 'text'
  delta: string
}

/**
 * Which implementation of the agent answers: Strands Python (the backend itself) or the
 * Strands Rust sidecar. Events without `engine` are the Python engine's.
 */
export type Engine = 'python' | 'rust'

/** One engine the caller may use (`GET /api/engines`), with the SDK versions it runs on. */
export interface EngineInfo {
  id: Engine
  label: string
  sdk: Record<string, string>
}

export interface DoneEvent {
  type: 'done'
  engine?: Engine
  elapsed_ms: number
  models_tried: string[]
  total_tool_calls?: number
  input_tokens?: number
  output_tokens?: number
  total_tokens?: number
  cached_tokens?: number
  llm_calls?: number
  ttft_ms?: number | null
  /** LLM Observability ids of the agent span; only when Datadog is on. Used by 👍/👎. */
  trace_id?: string | null
  span_id?: string | null
}

export interface ErrorEvent {
  type: 'error'
  message?: string
}

export type SseEvent =
  | StartEvent
  | AgentInitEvent
  | LlmCallEvent
  | ModelAttemptEvent
  | ToolCallEvent
  | ToolResultEvent
  | UiResourceEvent
  | TextEvent
  | DoneEvent
  | ErrorEvent

/** Events kept for the "ver cómo lo pensó" panel. */
export type TraceEvent = AgentInitEvent | LlmCallEvent | ModelAttemptEvent | ToolCallEvent | ToolResultEvent

// ── Chat ─────────────────────────────────────────────────────────

/** An assistant reply is an ordered list of text and widget parts, as they streamed in. */
export type MessagePart =
  | { kind: 'text'; text: string }
  | { kind: 'widget'; event: UiResourceEvent }
  | FormPart

/**
 * What a prompt form holds: lists for `team`/`pokemon`/`types`/`multi` (a `pokemon` is a
 * list of at most one, so every picker shares code), a string for the rest. A field the
 * user never touched is absent and reads as its default (`compose.withDefaults`).
 */
export type FormValue = string | string[]
export type FormValues = Record<string, FormValue>

/**
 * A prompt form drawn as part of a Dexter message (#95). Opened on the client from the
 * welcome cards, the ⚡ button or the `/` menu, without a model call.
 */
export interface FormPart {
  kind: 'form'
  id: string
  /** MCP prompt name, e.g. `battle/team-preview`. */
  prompt: string
  values: FormValues
  /** Slugs each Pokémon field got at random (🎲 rerolls only those). */
  rolled?: Record<string, string[]>
  status: 'open' | 'sent' | 'cancelled'
  source: 'menu' | 'agent'
}

/** A structured prompt as sent: what the user card shows and "Editar y reenviar" reopens. */
export interface SentPrompt {
  name: string
  title: string
  icon: string | null
  arguments: Record<string, string>
  values: FormValues
  /** Every Pokémon slug of the form, for the card's sprites. */
  pokemon: string[]
}

export interface UserMessage {
  id: string
  role: 'user'
  text: string
  /** Present when the message came from a prompt form. */
  prompt?: SentPrompt
}

export interface AssistantMessage {
  id: string
  role: 'assistant'
  parts: MessagePart[]
  traces: TraceEvent[]
  status: 'streaming' | 'done' | 'error'
  done?: DoneEvent
  error?: string
  /** The user's 👍/👎, persisted with the message. */
  feedback?: FeedbackValue
  /** The engine that was asked; absent = Python (also every reply from before there were two). */
  engine?: Engine
}

export type FeedbackValue = 'up' | 'down'

export type ChatMessage = UserMessage | AssistantMessage

// ── MCP Apps ─────────────────────────────────────────────────────

export interface UiResourceCsp {
  connectDomains?: string[]
  resourceDomains?: string[]
  frameDomains?: string[]
  baseUriDomains?: string[]
}

/** Response of GET /api/ui-resource. */
export interface UiResource {
  uri: string
  mimeType: string
  html: string
  csp: UiResourceCsp
  permissions: Record<string, unknown>
  prefersBorder?: boolean | null
}

// ── Wiki content (lessons shown in the trace panel) ──────────────

export interface WikiLesson {
  id: string
  title: string
  level: string
  tags: string[]
  related_events: string[]
  related_nodes: string[]
  body_md: string
}

export interface EventCatalogEntry {
  description_md: string
  related_lesson_id: string
  related_node_id: string
}

export type EventsCatalog = Record<string, EventCatalogEntry>

// ── MCP capabilities ─────────────────────────────────────────────

export interface PromptArg {
  name: string
  description?: string
  required?: boolean
}

export type PromptControl = 'team' | 'pokemon' | 'type' | 'types' | 'choice' | 'multi' | 'text'

export interface PromptOption {
  value: string
  label: string
}

/** One argument of a prompt form, as `GET /api/prompts` describes it (backend/prompt_forms.py). */
export interface PromptField {
  name: string
  label: string
  /** An unknown control is drawn as `text`. */
  control: PromptControl
  required: boolean
  options?: PromptOption[]
  default?: string | string[]
  max?: number
  max_length?: number
  help?: string
}

export interface PromptFormSchema {
  title: string
  description: string
  group: string
  icon: string | null
  fields: PromptField[]
}

export interface McpPrompt {
  name: string
  description?: string
  arguments?: PromptArg[]
  form?: PromptFormSchema
}

export interface SlashPrompt {
  group: string
  name: string
  /** Spanish title from the form; the prompt name when there is no form. */
  title: string
  icon: string | null
  desc: string
  /** Pasted into the box: only the fallback examples (no MCP prompt list) use it. */
  template?: string
  isMcp?: boolean
  form?: PromptFormSchema
}

export interface McpTool {
  name: string
  description: string
  input_schema?: Record<string, unknown>
  ui_resource_uri?: string | null
}

export interface McpResource {
  uri: string
  name: string
  description: string
  mime_type: string
}
