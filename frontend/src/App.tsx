import { FormEvent, KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import {
  AuthMe,
  Channel,
  Episode,
  SourceChunk,
  askQuestion,
  authLogout,
  authMe,
  deleteChannel,
  deleteEpisode,
  googleLoginUrl,
  health,
  ingestChannel,
  listChannels,
  listEpisodes,
} from "./api";

type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  sources?: SourceChunk[];
  pending?: boolean;
  error?: boolean;
};

function formatTs(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h) return `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  return `${m}:${String(sec).padStart(2, "0")}`;
}

function statusLabel(status: Episode["status"]): string {
  switch (status) {
    case "ready":
      return "Ready";
    case "processing":
      return "Transcribing";
    case "pending":
      return "Queued";
    case "failed":
      return "Failed";
  }
}

function uid() {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export default function App() {
  const [url, setUrl] = useState("");
  const [maxEpisodes, setMaxEpisodes] = useState(5);
  const [channels, setChannels] = useState<Channel[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [episodes, setEpisodes] = useState<Episode[]>([]);
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [ingesting, setIngesting] = useState(false);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [openaiOk, setOpenaiOk] = useState<boolean | null>(null);
  const [auth, setAuth] = useState<AuthMe | null>(null);
  const threadRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const refreshChannels = useCallback(async () => {
    const data = await listChannels();
    setChannels(data);
    return data;
  }, []);

  const refreshEpisodes = useCallback(async (channelId: number) => {
    const data = await listEpisodes(channelId);
    setEpisodes(data);
    return data;
  }, []);

  useEffect(() => {
    health()
      .then((h) => setOpenaiOk(h.openai_configured))
      .catch(() => setOpenaiOk(false));
    authMe()
      .then(setAuth)
      .catch(() => setAuth(null));
    refreshChannels().catch((e) => setError(String(e.message || e)));

    const params = new URLSearchParams(window.location.search);
    if (params.get("sso") === "ok") {
      window.history.replaceState({}, "", window.location.pathname);
      authMe().then(setAuth).catch(() => undefined);
    }
  }, [refreshChannels]);

  async function onLogout() {
    try {
      await authLogout();
      setAuth((prev) =>
        prev
          ? { ...prev, signed_in: false, email: null, name: null, picture: null }
          : null
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  useEffect(() => {
    if (selectedId == null) {
      setEpisodes([]);
      return;
    }
    refreshEpisodes(selectedId).catch((e) => setError(String(e.message || e)));
  }, [selectedId, refreshEpisodes]);

  useEffect(() => {
    if (selectedId == null) return;
    const busy = episodes.some((e) => e.status === "pending" || e.status === "processing");
    if (!busy) return;
    const id = window.setInterval(() => {
      refreshEpisodes(selectedId).catch(() => undefined);
      refreshChannels().catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(id);
  }, [episodes, selectedId, refreshEpisodes, refreshChannels]);

  useEffect(() => {
    const el = threadRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages, asking]);

  async function onIngest(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setIngesting(true);
    try {
      const res = await ingestChannel(url.trim(), maxEpisodes);
      setUrl("");
      const data = await refreshChannels();
      setSelectedId(res.channel.id);
      if (!data.find((c) => c.id === res.channel.id)) {
        setChannels((prev) => [res.channel, ...prev]);
      }
      setEpisodes(res.episodes);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setIngesting(false);
    }
  }

  async function sendMessage(raw: string) {
    const text = raw.trim();
    if (!text || asking) return;

    setError(null);
    const history = messages
      .filter((m) => !m.pending && !m.error)
      .map((m) => ({ role: m.role, content: m.content }));

    const userMsg: ChatMessage = { id: uid(), role: "user", content: text };
    const pendingId = uid();
    setMessages((prev) => [
      ...prev,
      userMsg,
      { id: pendingId, role: "assistant", content: "Searching episodes…", pending: true },
    ]);
    setQuestion("");
    setAsking(true);

    try {
      const res = await askQuestion(text, selectedId, history);
      setMessages((prev) =>
        prev.map((m) =>
          m.id === pendingId
            ? {
                id: pendingId,
                role: "assistant",
                content: res.answer,
                sources: res.sources,
              }
            : m
        )
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setMessages((prev) =>
        prev.map((m) =>
          m.id === pendingId
            ? {
                id: pendingId,
                role: "assistant",
                content: msg,
                error: true,
              }
            : m
        )
      );
    } finally {
      setAsking(false);
      inputRef.current?.focus();
    }
  }

  function onAsk(e: FormEvent) {
    e.preventDefault();
    void sendMessage(question);
  }

  function onComposerKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void sendMessage(question);
    }
  }

  function clearChat() {
    setMessages([]);
    setQuestion("");
    inputRef.current?.focus();
  }

  async function onDeleteChannel(channelId: number, name: string) {
    if (!window.confirm(`Delete “${name}” and all its episodes?`)) return;
    setError(null);
    try {
      await deleteChannel(channelId);
      if (selectedId === channelId) {
        setSelectedId(null);
        setEpisodes([]);
      }
      await refreshChannels();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function onDeleteEpisode(episodeId: number, title: string) {
    if (!window.confirm(`Delete episode “${title}”?`)) return;
    setError(null);
    try {
      await deleteEpisode(episodeId);
      const data = await refreshChannels();
      if (selectedId != null) {
        const stillThere = data.find((c) => c.id === selectedId);
        if (!stillThere) {
          setSelectedId(null);
          setEpisodes([]);
        } else {
          await refreshEpisodes(selectedId);
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  const selected = channels.find((c) => c.id === selectedId) || null;
  const readyCount = episodes.filter((e) => e.status === "ready").length;

  return (
    <div className="page">
      <div className="atmosphere" aria-hidden="true" />
      <div className="grain" aria-hidden="true" />

      <header className="hero">
        <div className="topbar">
          <p className="brand">Groundcast</p>
          <div className="sso">
            {auth?.signed_in ? (
              <>
                <span className="sso-user" title={auth.email || undefined}>
                  {auth.name || auth.email}
                </span>
                <button type="button" className="ghost" onClick={() => void onLogout()}>
                  Sign out
                </button>
              </>
            ) : auth?.google_oauth_configured ? (
              <a className="sso-btn" href={googleLoginUrl()}>
                Sign in with Google
              </a>
            ) : (
              <span className="sso-hint">SSO not configured</span>
            )}
          </div>
        </div>
        <h1>Ask any channel. Answers from the episodes themselves.</h1>
        <p className="lede">
          Paste a YouTube channel/video or Google Drive file URL. Sign in with Google
          to ingest private Drive files. We pull captions — or Whisper when needed —
          and ground every answer in timestamped sources.
        </p>

        <form className="ingest" onSubmit={onIngest}>
          <label className="sr-only" htmlFor="url">
            Channel, video, or Drive URL
          </label>
          <input
            id="url"
            type="url"
            required
            placeholder="YouTube or Google Drive URL"
            value={url}
            onChange={(ev) => setUrl(ev.target.value)}
          />
          <label className="max-eps">
            <span>Episodes</span>
            <input
              type="number"
              min={1}
              max={50}
              value={maxEpisodes}
              onChange={(ev) => setMaxEpisodes(Number(ev.target.value) || 1)}
            />
          </label>
          <button type="submit" disabled={ingesting || !url.trim()}>
            {ingesting ? "Ingesting…" : "Ingest"}
          </button>
        </form>

        {openaiOk === false && (
          <p className="banner warn">Set AGENT_API_KEY in .env before asking questions.</p>
        )}
        {error && <p className="banner error">{error}</p>}
      </header>

      <main className="workspace">
        <section className="library" aria-label="Library">
          <h2>Library</h2>
          {channels.length === 0 ? (
            <p className="empty">No channels yet. Ingest one above.</p>
          ) : (
            <ul className="channel-list">
              {channels.map((ch) => (
                <li key={ch.id} className="channel-row">
                  <button
                    type="button"
                    className={ch.id === selectedId ? "active" : ""}
                    onClick={() => setSelectedId(ch.id)}
                  >
                    <span className="ch-name">{ch.name || "Untitled"}</span>
                    <span className="ch-meta">
                      {ch.ready_count}/{ch.episode_count} ready
                    </span>
                  </button>
                  <button
                    type="button"
                    className="ghost danger-ghost"
                    title="Delete channel"
                    onClick={() => void onDeleteChannel(ch.id, ch.name || "Untitled")}
                  >
                    Delete
                  </button>
                </li>
              ))}
            </ul>
          )}

          {selected && (
            <div className="episodes">
              <h3>{selected.name}</h3>
              <ul>
                {episodes.map((ep) => (
                  <li key={ep.id} className={`ep status-${ep.status}`}>
                    <a href={ep.url} target="_blank" rel="noreferrer">
                      {ep.title}
                    </a>
                    <span className={`pill ${ep.status}`}>{statusLabel(ep.status)}</span>
                    <button
                      type="button"
                      className="ghost danger-ghost ep-del"
                      title="Delete episode"
                      onClick={() => void onDeleteEpisode(ep.id, ep.title)}
                    >
                      Delete
                    </button>
                    {ep.transcript_source && (
                      <span className="src">{ep.transcript_source}</span>
                    )}
                    {ep.error_message && (
                      <span className="ep-err" title={ep.error_message}>
                        {ep.error_message}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>

        <section className="chat" aria-label="Chat">
          <div className="chat-head">
            <div>
              <h2>Chat</h2>
              <p className="ask-hint">
                {selected
                  ? readyCount
                    ? `Grounded in ${readyCount} ready episode${readyCount === 1 ? "" : "s"} from ${selected.name}.`
                    : "Waiting for episodes to finish ingesting…"
                  : "Select a channel to scope answers, or chat across everything."}
              </p>
            </div>
            {messages.length > 0 && (
              <button type="button" className="ghost" onClick={clearChat}>
                Clear
              </button>
            )}
          </div>

          <div className="chat-shell">
            <div className="chat-thread" ref={threadRef} role="log" aria-live="polite">
              {messages.length === 0 ? (
                <div className="chat-empty">
                  <p>Ask something about an ingested episode.</p>
                  <p className="chat-empty-sub">Follow-ups work — keep the conversation going.</p>
                </div>
              ) : (
                messages.map((m) => (
                  <article
                    key={m.id}
                    className={`bubble ${m.role}${m.pending ? " pending" : ""}${m.error ? " error" : ""}`}
                  >
                    <span className="bubble-role">{m.role === "user" ? "You" : "Groundcast"}</span>
                    <p className="bubble-body">{m.content}</p>
                    {m.sources && m.sources.length > 0 && (
                      <div className="bubble-sources">
                        <span className="sources-label">Sources</span>
                        <ol>
                          {m.sources.map((s, i) => (
                            <li key={`${m.id}-${s.episode_id}-${s.start_s}-${i}`}>
                              <a href={s.url} target="_blank" rel="noreferrer">
                                {s.episode_title} @ {formatTs(s.start_s)}
                              </a>
                            </li>
                          ))}
                        </ol>
                      </div>
                    )}
                  </article>
                ))
              )}
            </div>

            <form className="composer" onSubmit={onAsk}>
              <label className="sr-only" htmlFor="question">
                Message
              </label>
              <textarea
                id="question"
                ref={inputRef}
                rows={2}
                required
                placeholder="Ask a question… (Enter to send, Shift+Enter for newline)"
                value={question}
                onChange={(ev) => setQuestion(ev.target.value)}
                onKeyDown={onComposerKey}
                disabled={asking}
              />
              <button type="submit" disabled={asking || !question.trim()}>
                {asking ? "…" : "Send"}
              </button>
            </form>
          </div>
        </section>
      </main>

      <footer className="foot">
        <span>Captions first. Whisper when needed. pgvector under the hood.</span>
      </footer>
    </div>
  );
}
