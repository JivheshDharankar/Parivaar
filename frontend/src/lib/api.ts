export interface Transcript {
  transcript: string;
  language_code: string;
  mock: boolean;
}

export interface Speech {
  audio_base64: string;
  audio_format: string;
  mock: boolean;
}

export type IntentKind =
  | "create_reminder"
  | "send_message"
  | "ask_last_called"
  | "general_question"
  | "unclear";

export interface IntentResponse {
  intent: IntentKind;
  person_name: string | null;
  task: string | null;
  remind_at_iso: string | null;
  message_text: string | null;
  reply_text: string;
  needs_clarification: boolean;
  created: { type: "reminder" | "message"; id: number } | null;
  mock: boolean;
}

export class ApiError extends Error {
  code?: string;
  constructor(message: string, code?: string) {
    super(message);
    this.name = "ApiError";
    this.code = code;
  }
}

async function parseOrThrow<T>(resp: Response): Promise<T> {
  const data = await resp.json().catch(() => null);
  if (!resp.ok) {
    const message =
      data?.error?.message ??
      "Something went wrong. Please try again. / कुछ गड़बड़ हुई, फिर कोशिश करें।";
    throw new ApiError(message, data?.error?.code);
  }
  return data as T;
}

export const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "")
  .trim()
  .replace(/\/+$/, "");

function apiUrl(path: string): string {
  return API_BASE ? `${API_BASE}${path}` : path;
}

export async function transcribeAudio(blob: Blob): Promise<Transcript> {
  const form = new FormData();
  form.append("file", blob, "recording.webm");
  const resp = await fetch(apiUrl("/api/transcribe"), { method: "POST", body: form });
  return parseOrThrow<Transcript>(resp);
}

const ttsCache = new Map<string, Speech>();

export function clearTtsCache(): void {
  ttsCache.clear();
}

export async function speakText(
  text: string,
  languageCode: string,
): Promise<Speech> {
  const resp = await fetch(apiUrl("/api/speak"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, language_code: languageCode }),
  });
  return parseOrThrow<Speech>(resp);
}

export async function speakTextCached(
  text: string,
  languageCode: string,
): Promise<{ speech: Speech; cached: boolean }> {
  const key = `${languageCode}::${text.trim()}`;
  const hit = ttsCache.get(key);
  if (hit) {
    return { speech: hit, cached: true };
  }
  const speech = await speakText(text, languageCode);
  if (speech?.audio_base64) {
    if (ttsCache.size >= 40) {
      const oldest = ttsCache.keys().next().value;
      if (oldest !== undefined) ttsCache.delete(oldest);
    }
    ttsCache.set(key, speech);
  }
  return { speech, cached: false };
}

export async function parseIntent(
  text: string,
  language: string,
): Promise<IntentResponse> {
  const resp = await fetch(apiUrl("/api/intent"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, language }),
  });
  return parseOrThrow<IntentResponse>(resp);
}

export async function playBase64Audio(base64: string, format = "wav"): Promise<boolean> {
  try {
    const audio = new Audio(`data:audio/${format};base64,${base64}`);
    const p = audio.play();
    if (p && typeof p.then === "function") {
      await p;
    }
    return true;
  } catch {
    return false;
  }
}

/* ------------------------- Family / reminders / messages ------------------------- */

export interface FamilyMember {
  id: number;
  name: string;
  relation: string;
  language: string;
  last_talked_at: string | null;
  created_at: string;
}

export interface Reminder {
  id: number;
  title: string;
  person_id: number | null;
  due_at: string;
  done: boolean;
  created_at: string;
}

export interface FamilyMessage {
  id: number;
  person_id: number;
  body: string;
  language: string;
  direction: "out" | "in";
  translated_text?: string | null;
  translated_from?: string | null;
  created_at: string;
}

export interface Translation {
  translated_text: string;
  source_language: string;
  target_language: string;
  mock: boolean;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(apiUrl(url), {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  return parseOrThrow<T>(resp);
}

export const fetchFamily = () => request<FamilyMember[]>("/api/family");
export const createFamilyMember = (body: {
  name: string;
  relation: string;
  language: string;
}) =>
  request<FamilyMember>("/api/family", {
    method: "POST",
    body: JSON.stringify(body),
  });
export const updateFamilyMember = (
  id: number,
  body: { name?: string; relation?: string; language?: string },
) =>
  request<FamilyMember>(`/api/family/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
export const deleteFamilyMember = (id: number) =>
  request<{ deleted: boolean; id: number }>(`/api/family/${id}`, {
    method: "DELETE",
  });
export const markTalked = (id: number) =>
  request<FamilyMember>(`/api/family/${id}/talked`, { method: "PATCH" });

export const fetchReminders = () => request<Reminder[]>("/api/reminders");
export const createReminder = (body: {
  title: string;
  person_id: number | null;
  due_at: string;
}) =>
  request<Reminder>("/api/reminders", {
    method: "POST",
    body: JSON.stringify(body),
  });
export const patchReminder = (id: number, done: boolean) =>
  request<Reminder>(`/api/reminders/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ done }),
  });
export const updateReminder = (
  id: number,
  body: {
    done?: boolean;
    title?: string;
    person_id?: number | null;
    due_at?: string;
  },
) =>
  request<Reminder>(`/api/reminders/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
export const deleteReminder = (id: number) =>
  request<{ deleted: boolean; id: number }>(`/api/reminders/${id}`, {
    method: "DELETE",
  });

export const fetchMessages = () => request<FamilyMessage[]>("/api/messages");
export const createMessage = (body: {
  person_id: number;
  body: string;
  language: string;
  direction?: "out" | "in";
}) =>
  request<FamilyMessage>("/api/messages", {
    method: "POST",
    body: JSON.stringify(body),
  });
export const deleteMessage = (id: number) =>
  request<{ deleted: boolean; id: number }>(`/api/messages/${id}`, {
    method: "DELETE",
  });

export const translateMessage = (id: number) =>
  request<FamilyMessage>(`/api/messages/${id}/translate`, {
    method: "POST",
  });

export const translateText = (
  text: string,
  sourceLanguage: string,
  targetLanguage: string,
) =>
  request<Translation>("/api/translate", {
    method: "POST",
    body: JSON.stringify({
      text,
      source_language: sourceLanguage,
      target_language: targetLanguage,
    }),
  });
