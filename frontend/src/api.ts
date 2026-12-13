const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";

export type Channel = {
  id: number;
  url: string;
  name: string;
  platform: string;
  created_at: string;
  episode_count: number;
  ready_count: number;
};

export type Episode = {
  id: number;
  channel_id: number;
  video_id: string;
  title: string;
  url: string;
  published_at: string | null;
  duration_s: number | null;
  transcript_source: string | null;
  status: "pending" | "processing" | "ready" | "failed";
  error_message: string | null;
};

export type SourceChunk = {
  episode_id: number;
  episode_title: string;
  url: string;
  start_s: number;
  end_s: number;
  text: string;
  score: number;
};

export type ChatTurn = {
  role: "user" | "assistant";
  content: string;
};

export type AskResponse = {
  answer: string;
  sources: SourceChunk[];
};

export type AuthMe = {
  signed_in: boolean;
  email: string | null;
  name: string | null;
  picture: string | null;
  google_oauth_configured: boolean;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || JSON.stringify(body);
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export function listChannels() {
  return request<Channel[]>("/api/channels");
}

export function listEpisodes(channelId: number) {
  return request<Episode[]>(`/api/channels/${channelId}/episodes`);
}

export function ingestChannel(url: string, maxEpisodes: number) {
  return request<{ channel: Channel; episodes: Episode[]; message: string }>("/api/channels", {
    method: "POST",
    body: JSON.stringify({ url, max_episodes: maxEpisodes }),
  });
}

export function deleteChannel(channelId: number) {
  return request<{ ok: boolean; deleted: string; id: number }>(`/api/channels/${channelId}`, {
    method: "DELETE",
  });
}

export function deleteEpisode(episodeId: number) {
  return request<{ ok: boolean; deleted: string; id: number; channel_id: number }>(
    `/api/episodes/${episodeId}`,
    { method: "DELETE" }
  );
}

export function askQuestion(
  question: string,
  channelId: number | null,
  history: ChatTurn[] = []
) {
  return request<AskResponse>("/api/ask", {
    method: "POST",
    body: JSON.stringify({
      question,
      channel_id: channelId,
      history,
    }),
  });
}

export function health() {
  return request<{
    status: string;
    openai_configured: boolean;
    google_oauth_configured: boolean;
  }>("/api/health");
}

export function authMe() {
  return request<AuthMe>("/api/auth/me");
}

export function authLogout() {
  return request<{ ok: boolean }>("/api/auth/logout", { method: "POST" });
}

export function googleLoginUrl() {
  return `${API_URL}/api/auth/google`;
}
