import { AnimatePresence, motion } from "motion/react";
import {
  type ReactNode,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Link } from "react-router";

import type { Suggestion } from "../../audio/suggestions";
import { errorMessage } from "../../api/client";
import type {
  AIProvider,
  AssistantRun,
  ConversationMessage,
  ConversationSummary,
  ProviderId,
  Render,
  TokenUsage,
  ToolCallRecord,
  Track,
} from "../../api/types";
import { collapse, fadeUp, stagger } from "../../design/motion";
import type { TrackColorInfo } from "../../design/trackColors";
import {
  type AssistantAttachment,
  useAssistantChat,
  useAssistantOverview,
  useAssistantView,
  useConversation,
  useConversations,
  useCreateConversation,
  useDeleteConversation,
  useRenameConversation,
} from "../../hooks/useAssistant";
import { type LiveTurn, liveText } from "../../hooks/assistantRuns";
import { useProject } from "../../hooks/useProjects";
import { useRenders } from "../../hooks/useStudio";
import { Composer, type ComposerReference } from "../assistant/Composer";
import {
  AssistantContext,
  type AssistantContextValue,
  defaultColorOf,
  useAssistantContext,
} from "../assistant/context";
import { FeedbackControls } from "../assistant/FeedbackControls";
import {
  candidateRenderIds,
  contextLines,
  PROVIDER_NAMES,
  parseContext,
  splitMentions,
  stateLabel,
  sumUsage,
  targetTrackIds,
  usageLabel,
} from "../assistant/format";
import { MessageText } from "../assistant/MessageText";
import { PreferencePrompt } from "../assistant/PreferencePrompt";
import { PreviewCard } from "../assistant/PreviewCard";
import { InferenceBadge, ProviderPicker } from "../assistant/ProviderPicker";
import { RenderCard } from "../assistant/RenderCard";
import { ToolCard } from "../assistant/ToolCard";
import { TrackChip } from "../assistant/TrackChip";
import { Button, IconButton } from "../ui/Button";
import { Dialog } from "../ui/Dialog";
import { AudioLines } from "../ui/Feedback";
import { Icon, type IconName } from "../ui/Icon";
import { Menu, MenuItem, MenuLabel, MenuSeparator } from "../ui/Menu";
import "../../styles/assistant.css";

/** View state value for "an empty conversation that starts on send". */
const NEW = "new";
const NO_TRACKS: Track[] = [];
const NO_RENDERS: Render[] = [];
const MAX_MESSAGE = 8000;

interface AssistantPanelProps {
  projectId: string;
  provider: AIProvider;
  suggestions: Suggestion[];
  busyId: string | null;
  error: string | null;
  onAction: (suggestion: Suggestion) => void;
  onOpenSettings: () => void;
  /** "panel": the studio side panel. "full": Agent Only, a centered conversation. */
  variant?: "panel" | "full";
  /** Shows a collapse button in the panel variant. */
  onCollapse?: () => void;
  /** Tracks of the session, for colored mentions, tool cards, and references. */
  tracks?: Track[];
  colorOf?: (track: Track) => TrackColorInfo;
  /** Tracks the studio points the assistant at; sent as text context with each message. */
  referencedTracks?: Track[];
  onRemoveReference?: (id: number) => void;
  /** Track ids a running tool call targets; an empty set when idle. */
  onProcessingChange?: (trackIds: ReadonlySet<number>) => void;
}

const CREATIVE_PROMPTS: { text: string; icon: IconName }[] = [
  { text: "Make my vocals warmer", icon: "mic" },
  { text: "Give the drums more punch", icon: "drum" },
  { text: "Make this mix sound wider", icon: "waves" },
  { text: "Master this for release", icon: "gauge" },
  { text: "Compare my mix with this reference", icon: "headphones" },
];

// Pieces

function RenderCards({ calls }: { calls: ToolCallRecord[] }) {
  return (
    <AssistantContext.Consumer>
      {({ renders }) => {
        const seen = new Set<string>();
        const found: Render[] = [];
        for (const call of calls) {
          for (const id of candidateRenderIds(call)) {
            const render = renders.get(id);
            if (render && !seen.has(id)) {
              seen.add(id);
              found.push(render);
            }
          }
        }
        if (found.length === 0) return null;
        return (
          <div className="ai-renders">
            {found.map((render) => (
              <RenderCard key={render.id} render={render} />
            ))}
          </div>
        );
      }}
    </AssistantContext.Consumer>
  );
}

function ToolList({ calls }: { calls: ToolCallRecord[] }) {
  if (calls.length === 0) return null;
  return (
    <ul className="ai-tools" aria-label="What the assistant did">
      {calls.map((call) => (
        <ToolCard key={call.call_id} call={call} />
      ))}
    </ul>
  );
}

function UsageNote({ usage }: { usage: TokenUsage | null }) {
  const label = usageLabel(usage);
  return label && <p className="ai-usage">{label}</p>;
}

function UserMessage({ content, trackIds }: { content: string; trackIds: number[] }) {
  const { attachments: written, text } = parseContext(content);
  const { tracks } = useAssistantContext();
  const selected = trackIds.map((id) => ({
    kind: "track" as const,
    id,
    name: tracks.find((t) => t.id === id)?.name ?? `Track ${id}`,
  }));
  // A track the text already names shows as a chip there.
  const attachments = [
    ...selected.filter(
      (track) =>
        !written.some((a) => a.kind === "track" && a.id === track.id) &&
        !splitMentions(text, tracks).some((p) => p.kind === "track" && p.track.id === track.id),
    ),
    ...written,
  ];
  return (
    <li className="ai-msg" data-role="user">
      <span className="visually-hidden">You:</span>
      <div className="ai-bubble">
        {text && <MessageText text={text} />}
        {attachments.length > 0 && <AttachmentChips attachments={attachments} />}
      </div>
    </li>
  );
}

function AttachmentChips({ attachments }: { attachments: AssistantAttachment[] }) {
  return (
    <AssistantContext.Consumer>
      {({ tracks }) => (
        <ul className="ai-msg-refs" aria-label="References">
          {attachments.map((attachment) => {
            const track =
              attachment.kind === "track" ? tracks.find((t) => t.id === attachment.id) : undefined;
            return (
              <li key={`${attachment.kind}-${attachment.id}`}>
                {track ? (
                  <TrackChip track={track} />
                ) : (
                  <span className="ai-ref-chip">
                    <Icon name={attachment.kind === "render" ? "disc" : "music"} size={13} />
                    <span>{attachment.name}</span>
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </AssistantContext.Consumer>
  );
}

function AssistantMessage({
  message,
  conversationId,
  run,
  onRetry,
}: {
  message: ConversationMessage;
  conversationId: string;
  /** The run behind this reply, if it changed the session. */
  run?: AssistantRun;
  /** Set on the last reply when it did not finish. */
  onRetry?: () => void;
}) {
  const { projectId } = useAssistantContext();
  return (
    <li className="ai-msg" data-role="assistant">
      <span className="visually-hidden">Assistant:</span>
      <ToolList calls={message.tool_calls} />
      {message.notices.map((notice, index) => (
        <p key={index} className="ai-notice">
          <Icon name="info" size={13} />
          {notice}
        </p>
      ))}
      {message.content && <MessageText text={message.content} />}
      <RenderCards calls={message.tool_calls} />
      {message.error && (
        <p className="ai-error" role="alert">
          <Icon name="error" size={14} />
          {message.error.message}
        </p>
      )}
      {message.status === "cancelled" && <p className="ai-notice">Stopped.</p>}
      {run && run.changes.length > 0 && <PreviewCard run={run} />}
      {onRetry && (
        <Button size="sm" variant="secondary" icon="refresh" onClick={onRetry}>
          {run && run.changes.length > 0 && run.decision !== "rejected" ? "Continue" : "Try again"}
        </Button>
      )}
      <UsageNote usage={message} />
      {message.status === "completed" && message.content && (
        <FeedbackControls
          projectId={projectId}
          target="message"
          targetId={message.id}
          conversationId={conversationId}
        />
      )}
    </li>
  );
}

function LiveReply({ turn }: { turn: LiveTurn }) {
  const text = liveText(turn);
  return (
    <>
      <UserMessage content={turn.prompt} trackIds={turn.selectedTrackIds} />
      <li className="ai-msg" data-role="assistant" aria-busy={turn.status === "streaming"}>
        <span className="visually-hidden">Assistant:</span>
        {turn.skills.length > 0 && (
          <ul className="ai-skills" aria-label="Skills in use">
            {turn.skills.map((skill) => (
              <li key={skill} className="tag tag-neutral">
                {skill}
              </li>
            ))}
          </ul>
        )}
        <ToolList calls={turn.toolCalls} />
        {turn.notices.map((notice, index) => (
          <p key={index} className="ai-notice">
            <Icon name="info" size={13} />
            {notice}
          </p>
        ))}
        {text && <MessageText text={text} />}
        {turn.status === "streaming" && !turn.partial && (
          <p className="ai-thinking">
            <AudioLines size={16} />
            <span>{stateLabel(turn.state, turn.renderSeconds)}</span>
          </p>
        )}
        <RenderCards calls={turn.toolCalls} />
        {turn.error && (
          <p className="ai-error" role="alert">
            <Icon name="error" size={14} />
            {turn.error}
          </p>
        )}
        <UsageNote usage={turn.usage} />
      </li>
    </>
  );
}

function Welcome({
  variant,
  canSend,
  onPrompt,
  children,
}: {
  variant: "panel" | "full";
  canSend: boolean;
  onPrompt: (text: string) => void;
  children?: ReactNode;
}) {
  return (
    <motion.div className="ai-welcome" variants={stagger(0.05)} initial="hidden" animate="visible">
      <motion.span className="ai-welcome-mark" variants={fadeUp} aria-hidden="true">
        <Icon name="sparkles" size={variant === "full" ? 26 : 20} />
      </motion.span>
      <motion.h3 className={variant === "full" ? "type-title" : "type-section"} variants={fadeUp}>
        What should we shape today?
      </motion.h3>
      <motion.p className="muted ai-welcome-lead" variants={fadeUp}>
        Describe the sound you want. The assistant reads your mix&apos;s measurements and can change
        gain, pan, and effects with Mixsmith&apos;s tools. It never hears or receives your audio
        files.
      </motion.p>
      {children}
      <motion.ul className="ai-prompts" variants={stagger(0.04)} aria-label="Suggested requests">
        {CREATIVE_PROMPTS.map((prompt) => (
          <motion.li key={prompt.text} variants={fadeUp}>
            <button
              type="button"
              className="ai-prompt"
              disabled={!canSend}
              onClick={() => onPrompt(prompt.text)}
            >
              <Icon name={prompt.icon} size={16} />
              <span>{prompt.text}</span>
            </button>
          </motion.li>
        ))}
      </motion.ul>
    </motion.div>
  );
}

function MixChecks({
  suggestions,
  busyId,
  error,
  onAction,
}: {
  suggestions: Suggestion[];
  busyId: string | null;
  error: string | null;
  onAction: (suggestion: Suggestion) => void;
}) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  if (suggestions.length === 0 && !error) return null;
  return (
    <section className="ai-checks" aria-label="Mix checks">
      <button
        type="button"
        className="ai-checks-toggle"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((value) => !value)}
      >
        <Icon name="activity" size={14} />
        <span>Mix checks</span>
        <span className="tag tag-neutral">{suggestions.length}</span>
        <span className="type-caption muted">rule-based, not AI</span>
        <Icon name="chevron-down" size={13} className="ai-tool-chevron" />
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            id={listId}
            className="ai-checks-body"
            variants={collapse}
            initial="collapsed"
            animate="expanded"
            exit="collapsed"
          >
            {error && (
              <p className="ai-error" role="alert">
                {error}
              </p>
            )}
            <ul className="ai-checks-list" data-lenis-prevent>
              {suggestions.map((suggestion) => (
                <li key={suggestion.id} className="ai-check" data-severity={suggestion.severity}>
                  <Icon name={suggestion.severity === "warning" ? "alert" : "info"} size={14} />
                  <div>
                    <p className="type-label">{suggestion.title}</p>
                    <p className="type-caption muted">{suggestion.detail}</p>
                    {suggestion.action && (
                      <Button
                        size="sm"
                        variant="secondary"
                        loading={busyId === suggestion.id}
                        disabled={busyId !== null}
                        onClick={() => onAction(suggestion)}
                      >
                        {busyId === suggestion.id ? "Working..." : suggestion.action.label}
                      </Button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
}

function HistoryMenu({
  conversations,
  currentId,
  title,
  disabled,
  onOpen,
  onNew,
  onRename,
  onDelete,
}: {
  conversations: ConversationSummary[];
  currentId: string | null;
  title: string;
  disabled: boolean;
  onOpen: (id: string) => void;
  onNew: () => void;
  onRename: () => void;
  onDelete: () => void;
}) {
  return (
    <Menu
      align="start"
      trigger={
        <button
          type="button"
          className="ai-history-trigger"
          aria-label={`Conversation: ${title}. Open history`}
        >
          <Icon name="list" size={15} />
          <span className="ai-history-title">{title}</span>
          <Icon name="chevron-down" size={13} />
        </button>
      }
    >
      <MenuItem icon="plus" onSelect={onNew} disabled={disabled}>
        New conversation
      </MenuItem>
      {conversations.length > 0 && <MenuSeparator />}
      {conversations.length > 0 && <MenuLabel>History</MenuLabel>}
      {conversations.slice(0, 30).map((c) => (
        <MenuItem
          key={c.id}
          icon={c.id === currentId ? "check" : c.running ? "audio-lines" : "bot"}
          disabled={disabled && c.id !== currentId}
          onSelect={() => onOpen(c.id)}
        >
          <span className="ai-history-item">
            <span className="ai-history-item-title">{c.title}</span>
            <span className="type-caption muted">
              {PROVIDER_NAMES[c.provider]} ·{" "}
              {new Date(c.updated_at).toLocaleDateString([], { month: "short", day: "numeric" })}
              {c.running ? " · replying" : ""}
            </span>
          </span>
        </MenuItem>
      ))}
      {currentId && (
        <>
          <MenuSeparator />
          <MenuItem icon="list" onSelect={onRename}>
            Rename this conversation
          </MenuItem>
          <MenuItem icon="trash" danger onSelect={onDelete} disabled={disabled}>
            Delete this conversation
          </MenuItem>
        </>
      )}
    </Menu>
  );
}

/** Keeps the log pinned to the bottom only while the user is already there. */
function useStickToBottom(resetKey: string | null, empty: boolean) {
  const scroller = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);

  useLayoutEffect(() => {
    const element = scroller.current;
    // The welcome text reads from the top; a conversation opens at its newest message.
    if (element) element.scrollTop = empty ? 0 : element.scrollHeight;
    atBottom.current = !empty;
  }, [resetKey, empty]);

  useEffect(() => {
    const element = scroller.current;
    const inner = content.current;
    if (!element || !inner) return;
    const onScroll = () => {
      atBottom.current = element.scrollHeight - element.scrollTop - element.clientHeight < 48;
    };
    const observer = new ResizeObserver(() => {
      if (atBottom.current) element.scrollTop = element.scrollHeight;
    });
    element.addEventListener("scroll", onScroll, { passive: true });
    observer.observe(inner);
    observer.observe(element);
    return () => {
      element.removeEventListener("scroll", onScroll);
      observer.disconnect();
    };
  }, []);

  return { scroller, content };
}

// The panel

export function AssistantPanel(props: AssistantPanelProps) {
  const project = useProject(props.projectId);
  const tracks = props.tracks ?? NO_TRACKS;
  const sessionId = tracks[0]?.session_id ?? project.data?.sessions[0]?.id ?? null;
  return sessionId === null ? (
    <PanelView {...props} sessionId={null} renders={NO_RENDERS} />
  ) : (
    <WithRenders {...props} sessionId={sessionId} />
  );
}

function WithRenders(props: AssistantPanelProps & { sessionId: number }) {
  const renders = useRenders(props.projectId, props.sessionId);
  return <PanelView {...props} renders={renders.data ?? NO_RENDERS} />;
}

function PanelView({
  projectId,
  provider,
  suggestions,
  busyId,
  error,
  onAction,
  onOpenSettings,
  variant = "panel",
  onCollapse,
  tracks = NO_TRACKS,
  colorOf = defaultColorOf,
  referencedTracks = NO_TRACKS,
  onRemoveReference,
  onProcessingChange,
  sessionId,
  renders,
}: AssistantPanelProps & { sessionId: number | null; renders: Render[] }) {
  const headingId = useId();
  const [view, update] = useAssistantView(projectId);
  const overview = useAssistantOverview();
  const conversations = useConversations(projectId);
  const create = useCreateConversation(projectId);
  const remove = useDeleteConversation(projectId);
  const [startError, setStartError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const rename = useRenameConversation(projectId);
  const [newTitle, setNewTitle] = useState<string | null>(null);

  const projectProvider: ProviderId | null = provider === "none" ? null : provider;
  const newProvider = view.provider ?? projectProvider;
  const latest = conversations.data?.find((c) => c.provider === newProvider)?.id ?? null;
  const conversationId = view.conversationId === NEW ? null : (view.conversationId ?? latest);
  const conversation = useConversation(projectId, conversationId);
  const chat = useAssistantChat(projectId, conversationId, conversation.data);

  const openProvider = conversation.data?.provider ?? (conversationId ? null : newProvider);
  const openModel = conversation.data ? conversation.data.model : view.model;
  const consent = overview.data?.config.codex.cloud_consent ?? true;
  const needsConsent = openProvider === "codex" && !consent;
  const replying = chat.live !== null;

  const blocked = !openProvider
    ? conversationId
      ? null
      : "Choose an assistant first"
    : needsConsent
      ? "Codex needs your OK in Settings"
      : null;

  // Track ids a running tool call is working on, for the studio to highlight.
  const processingRef = useRef(onProcessingChange);
  useLayoutEffect(() => {
    processingRef.current = onProcessingChange;
  }, [onProcessingChange]);
  const processingKey = (chat.live?.toolCalls ?? [])
    .filter((call) => call.ok === null)
    .flatMap((call) => targetTrackIds(call.arguments))
    .sort((a, b) => a - b)
    .join(",");
  useEffect(() => {
    const ids = processingKey ? processingKey.split(",").map(Number) : [];
    processingRef.current?.(new Set(ids));
  }, [processingKey]);
  useEffect(() => () => processingRef.current?.(new Set()), []);

  const context = useMemo<AssistantContextValue>(
    () => ({
      projectId,
      tracks,
      colorOf,
      renders: new Map(renders.map((r) => [r.id, r])),
    }),
    [projectId, tracks, colorOf, renders],
  );

  // References: the studio's tracks plus the ones attached here.
  const references: ComposerReference[] = [];
  const seen = new Set<string>();
  for (const track of referencedTracks) {
    seen.add(`track-${track.id}`);
    references.push({
      attachment: { kind: "track", id: track.id, name: track.name },
      track,
      onRemove: () => onRemoveReference?.(track.id),
    });
  }
  for (const attachment of view.attachments) {
    const key = `${attachment.kind}-${attachment.id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    references.push({
      attachment,
      track: attachment.kind === "track" ? tracks.find((t) => t.id === attachment.id) : undefined,
      onRemove: () =>
        update({
          attachments: view.attachments.filter(
            (a) => !(a.kind === attachment.kind && a.id === attachment.id),
          ),
        }),
    });
  }

  async function send(override?: string, overrideTracks?: number[]) {
    const text = (override ?? view.draft).trim();
    if (!text || replying || blocked) return;
    setStartError(null);
    let id = conversationId;
    if (!id) {
      if (!newProvider) return;
      try {
        id = (
          await create.mutateAsync({
            provider: newProvider,
            ...(view.model ? { model: view.model } : {}),
          })
        ).id;
        update({ conversationId: id });
      } catch (caught) {
        setStartError(errorMessage(caught));
        return;
      }
    }
    // A retried message brings its own tracks and already ends with its context lines.
    const context = overrideTracks ? "" : contextLines(references.map((r) => r.attachment));
    const content = context ? `${text}\n\n${context}` : text;
    if (content.length > MAX_MESSAGE) {
      setStartError("This message is too long. Shorten it or remove a reference.");
      return;
    }
    const selectedTrackIds =
      overrideTracks ??
      references.flatMap((r) => (r.attachment.kind === "track" ? [r.attachment.id] : []));
    const previous = { draft: view.draft, attachments: view.attachments };
    update({ draft: override === undefined ? "" : view.draft, attachments: [] });
    // Give the text back if the reply could not start, so nothing typed is lost.
    const started = await chat.send(id, {
      content,
      selectedTrackIds,
      ...(sessionId === null ? {} : { sessionId }),
    });
    if (!started) update(previous);
  }

  function startNew() {
    update({ conversationId: NEW });
  }

  async function deleteCurrent() {
    if (!conversationId) return;
    try {
      await remove.mutateAsync(conversationId);
      update({ conversationId: NEW });
      setConfirmDelete(false);
    } catch (caught) {
      setStartError(errorMessage(caught));
      setConfirmDelete(false);
    }
  }

  // The live reply stands in for its saved, still empty message.
  const liveRunId = chat.live && (chat.live.runId ?? conversation.data?.active_run_id);
  const messages = (conversation.data?.messages ?? []).filter(
    (message) => !liveRunId || message.run_id !== liveRunId,
  );
  const runs = new Map((conversation.data?.runs ?? []).map((run) => [run.id, run]));
  const lastMessage = messages[messages.length - 1];

  /** Ask again. After a partial change, "Continue" keeps what is done instead of repeating it. */
  function retry(message: ConversationMessage) {
    const run = message.run_id ? runs.get(message.run_id) : undefined;
    if (run && run.changes.length > 0 && run.decision !== "rejected") {
      void send("Continue", run.selected_track_ids);
      return;
    }
    const question = messages.find((m) => m.run_id === message.run_id && m.role === "user");
    if (question) void send(question.content, question.selected_track_ids);
  }
  const empty = messages.length === 0 && !chat.live;
  const totalUsage = usageLabel(sumUsage([...messages, chat.live?.usage ?? null]));
  const shownError = startError ?? chat.error;
  const { scroller, content } = useStickToBottom(conversationId, empty);
  const title = conversation.data?.title ?? "New conversation";

  const status = chat.live
    ? stateLabel(chat.live.state)
    : chat.error
      ? "The reply could not finish"
      : "";

  const picker = (
    <ProviderPicker
      provider={openProvider ?? newProvider}
      model={openModel}
      onChange={(nextProvider, nextModel) =>
        update({ provider: nextProvider, model: nextModel, conversationId: NEW })
      }
    />
  );

  const history = (
    <HistoryMenu
      conversations={conversations.data ?? []}
      currentId={conversationId}
      title={title}
      disabled={false}
      onOpen={(id) => update({ conversationId: id })}
      onNew={startNew}
      onRename={() => setNewTitle(title)}
      onDelete={() => setConfirmDelete(true)}
    />
  );

  return (
    <AssistantContext.Provider value={context}>
      <section
        className="ai-panel"
        data-variant={variant}
        aria-labelledby={headingId}
        onKeyDown={(event) => {
          if (event.key === "Escape" && replying && !event.defaultPrevented) {
            event.preventDefault();
            void chat.cancel();
          }
        }}
      >
        <header className="ai-header">
          <div className="ai-header-row">
            <h2 id={headingId} className={variant === "full" ? "visually-hidden" : "ai-title"}>
              <Icon name="sparkles" size={16} />
              Assistant
            </h2>
            {variant === "full" && history}
            <span className="ai-spacer" />
            {openProvider && variant === "panel" && <InferenceBadge provider={openProvider} />}
            {variant === "full" && picker}
            <IconButton icon="plus" label="New conversation" size="sm" onClick={startNew} />
            {variant === "panel" && onCollapse && (
              <IconButton
                icon="chevron-right"
                label="Collapse assistant"
                size="sm"
                onClick={onCollapse}
              />
            )}
          </div>
          {variant === "panel" && (
            <div className="ai-header-row ai-header-sub">
              {history}
              <span className="ai-spacer" />
              {picker}
            </div>
          )}
        </header>

        <div className="visually-hidden" role="status" aria-live="polite">
          {status}
        </div>

        <div className="ai-scroll" ref={scroller} data-lenis-prevent>
          <div className="ai-column" ref={content}>
            {needsConsent && (
              <div className="ai-banner" role="note">
                <Icon name="alert" size={16} />
                <p>
                  Codex runs in OpenAI&apos;s cloud. It starts only after you allow it in{" "}
                  <Link to="/settings">Settings</Link>. Audio files are never sent.
                </p>
              </div>
            )}
            {empty ? (
              <Welcome
                variant={variant}
                canSend={!blocked && !replying}
                onPrompt={(text) => void send(text)}
              >
                {!newProvider && !conversationId && (
                  <div className="ai-banner" role="note">
                    <Icon name="bot" size={16} />
                    <p>
                      Pick Ollama (runs on this machine) or Codex CLI (cloud) above, or set the
                      project&apos;s assistant.
                    </p>
                    <Button size="sm" variant="secondary" onClick={onOpenSettings}>
                      Project settings
                    </Button>
                  </div>
                )}
              </Welcome>
            ) : (
              <ol className="ai-log" aria-busy={replying} aria-label="Conversation">
                {messages.map((message) =>
                  message.role === "user" ? (
                    <UserMessage
                      key={message.id}
                      content={message.content}
                      trackIds={message.selected_track_ids}
                    />
                  ) : (
                    <AssistantMessage
                      key={message.id}
                      message={message}
                      conversationId={conversationId ?? ""}
                      run={message.run_id ? runs.get(message.run_id) : undefined}
                      onRetry={
                        message === lastMessage &&
                        !replying &&
                        !blocked &&
                        message.run_id !== null &&
                        (message.status === "failed" || message.status === "cancelled")
                          ? () => retry(message)
                          : undefined
                      }
                    />
                  ),
                )}
                {chat.live && <LiveReply turn={chat.live} />}
              </ol>
            )}
            {shownError && (
              <p className="ai-error" role="alert">
                <Icon name="error" size={14} />
                {shownError}
              </p>
            )}
          </div>
        </div>

        <div className="ai-dock">
          <div className="ai-column">
            <PreferencePrompt projectId={projectId} />
            <MixChecks
              suggestions={suggestions}
              busyId={busyId}
              error={error}
              onAction={onAction}
            />
            <Composer
              value={view.draft}
              onChange={(draft) => update({ draft })}
              onSubmit={() => void send()}
              onStop={() => void chat.cancel()}
              streaming={replying}
              blocked={blocked}
              busy={create.isPending}
              placeholder={
                openProvider
                  ? `Ask ${PROVIDER_NAMES[openProvider]} to shape your sound`
                  : "Choose an assistant to start"
              }
              references={references}
              attachableTracks={tracks}
              attachableRenders={renders.filter((r) => r.status === "done")}
              onAttach={(attachment) => update({ attachments: [...view.attachments, attachment] })}
            />
            {totalUsage && openProvider && (
              <p
                className="ai-usage ai-dock-note"
                title={`As reported by ${PROVIDER_NAMES[openProvider]}. Each reply reads its context again, so input adds up. Replies without a report are not counted.`}
              >
                Conversation: {totalUsage}
              </p>
            )}
            {openProvider === "codex" && variant === "full" && (
              <p className="type-caption muted ai-dock-note">
                Messages and tool results go to OpenAI. Audio files never do.
              </p>
            )}
          </div>
        </div>
      </section>

      <Dialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="Delete this conversation?"
        description="The saved conversation is removed from this project. Mixer changes it made stay."
        size="sm"
        footer={
          <>
            <Button onClick={() => setConfirmDelete(false)}>Keep it</Button>
            <Button
              variant="danger"
              icon="trash"
              loading={remove.isPending}
              onClick={() => void deleteCurrent()}
            >
              Delete
            </Button>
          </>
        }
      >
        <p className="muted">&ldquo;{title}&rdquo;</p>
      </Dialog>

      <Dialog
        open={newTitle !== null}
        onOpenChange={(open) => !open && setNewTitle(null)}
        title="Rename this conversation"
        size="sm"
      >
        <form
          className="ai-rename"
          onSubmit={(event) => {
            event.preventDefault();
            if (!conversationId || !newTitle?.trim()) return;
            rename.mutate(
              { id: conversationId, title: newTitle.trim() },
              { onSuccess: () => setNewTitle(null) },
            );
          }}
        >
          <label htmlFor={`${headingId}-rename`}>Name</label>
          <input
            id={`${headingId}-rename`}
            className="ai-feedback-input"
            value={newTitle ?? ""}
            maxLength={200}
            onChange={(event) => setNewTitle(event.target.value)}
          />
          {rename.error && (
            <p className="ai-error" role="alert">
              {errorMessage(rename.error)}
            </p>
          )}
          <Button type="submit" variant="primary" size="sm" loading={rename.isPending}>
            Save name
          </Button>
        </form>
      </Dialog>
    </AssistantContext.Provider>
  );
}
