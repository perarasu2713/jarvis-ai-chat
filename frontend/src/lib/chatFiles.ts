// Chat attachments: upload files/folders, then answer questions from them.
// Server side: src/openjarvis/server/chat_files_router.py (/v1/chat-files).
import { create } from 'zustand';
import { saveScoped, scopedKey } from './userScope';
import { getBase, authHeaders } from './api';

export interface Attachment {
  /** Local id until the upload returns the server id. */
  key: string;
  id?: string;
  name: string;
  kind?: string;
  chars?: number;
  status: 'uploading' | 'ready' | 'error';
  warning?: string;
  error?: string;
  /** Already shown on a sent message (so it isn't listed twice). */
  announced?: boolean;
  /** Folder upload: what's happening ("Reading 120 of 340 files…") or what was read. */
  detail?: string;
  /** Longer explanation shown on hover. */
  info?: string;
}

export interface UploadedFile {
  id?: string;
  name: string;
  kind?: string;
  chars?: number;
  warning?: string;
  error?: string;
}

/** Conversations that don't exist yet keep their files here until sent. */
export const NEW_CHAT = '__new__';

interface AttachmentState {
  byChat: Record<string, Attachment[]>;
  add: (chat: string, items: Attachment[]) => void;
  update: (chat: string, key: string, patch: Partial<Attachment>) => void;
  remove: (chat: string, key: string) => void;
  move: (from: string, to: string) => void;
}

// attachments belong to the signed-in user (see userScope.ts)
function load(): Record<string, Attachment[]> {
  const key = scopedKey('chat-files');
  if (!key) return {};
  try {
    const raw = JSON.parse(localStorage.getItem(key) || '{}');
    // uploads that never finished (page closed) are dropped
    const out: Record<string, Attachment[]> = {};
    for (const [chat, list] of Object.entries(raw as Record<string, Attachment[]>)) {
      const kept = (list || []).filter((a) => a.status === 'ready' && a.id);
      if (kept.length) out[chat] = kept;
    }
    return out;
  } catch {
    return {};
  }
}

function save(byChat: Record<string, Attachment[]>) {
  saveScoped('chat-files', JSON.stringify(byChat));
}

/** Reload after signing in or out. */
export function reloadAttachments(): void {
  useAttachments.setState({ byChat: load() });
}

export const useAttachments = create<AttachmentState>((set) => ({
  byChat: load(),
  add: (chat, items) =>
    set((s) => {
      const byChat = { ...s.byChat, [chat]: [...(s.byChat[chat] || []), ...items] };
      save(byChat);
      return { byChat };
    }),
  update: (chat, key, patch) =>
    set((s) => {
      const byChat = {
        ...s.byChat,
        [chat]: (s.byChat[chat] || []).map((a) => (a.key === key ? { ...a, ...patch } : a)),
      };
      save(byChat);
      return { byChat };
    }),
  remove: (chat, key) =>
    set((s) => {
      const byChat = { ...s.byChat, [chat]: (s.byChat[chat] || []).filter((a) => a.key !== key) };
      save(byChat);
      return { byChat };
    }),
  move: (from, to) =>
    set((s) => {
      if (!s.byChat[from]?.length) return s;
      const byChat = { ...s.byChat, [to]: [...(s.byChat[to] || []), ...s.byChat[from]] };
      delete byChat[from];
      save(byChat);
      return { byChat };
    }),
}));

async function detail(res: Response, fallback: string): Promise<string> {
  try {
    const d = await res.json();
    if (typeof d.detail === 'string') return d.detail;
  } catch { /* no body */ }
  if (res.status === 404) return 'The server is out of date: restart "jarvis serve" after installing the update.';
  if (res.status === 401) return 'Your session ended. Please sign in again.';
  if (res.status === 413) return 'That part of the folder is too large.';
  return `${fallback} (${res.status})`;
}

async function folderFetch(url: string, init: RequestInit, what: string): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(`${getBase()}${url}`, { ...init, headers: { ...authHeaders(), ...(init.headers || {}) } });
  } catch {
    throw new Error(`Couldn't reach Jarvis while ${what}. Check that "jarvis serve" is still running.`);
  }
  if (!res.ok) throw new Error(await detail(res, `Failed while ${what}`));
  return res;
}

/** Can Jarvis's server open a folder window on this computer? */
export async function localFolderAvailable(): Promise<boolean> {
  const host = window.location.hostname;
  if (!['localhost', '127.0.0.1', '[::1]'].includes(host)) return false;
  try {
    const res = await fetch(`${getBase()}/v1/chat-files/folder/local`, { headers: authHeaders() });
    return res.ok && (await res.json()).available === true;
  } catch {
    return false;
  }
}

export interface LocalFolderResult {
  cancelled?: boolean;
  id?: string;
  name?: string;
  chars?: number;
  warning?: string;
  read?: number;
  skipped?: number;
  unreadable?: number;
}

/** Let the server show the folder window and read the folder from disk. */
export async function readLocalFolder(path = ''): Promise<LocalFolderResult> {
  const res = await folderFetch('/v1/chat-files/folder/local', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  }, 'reading the folder');
  return res.json();
}

/** Folder uploads: start, send parts, finish (see folderUpload.ts). */
export const folderApi = {
  async start(name: string): Promise<string> {
    const res = await folderFetch('/v1/chat-files/folder/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    }, 'starting the folder upload');
    return (await res.json()).folder_id;
  },
  async part(folderId: string, zip: Blob): Promise<void> {
    const form = new FormData();
    form.append('file', zip, 'part.zip');
    await folderFetch(`/v1/chat-files/folder/${folderId}/part`, { method: 'POST', body: form }, 'sending the folder');
  },
  async finish(folderId: string, tree: string): Promise<{ id?: string; chars?: number; warning?: string; error?: string }> {
    const res = await folderFetch(`/v1/chat-files/folder/${folderId}/finish`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tree }),
    }, 'finishing the folder upload');
    return res.json();
  },
};

export async function uploadChatFiles(
  files: File[],
  paths: string[],
  model = '',
  privateFiles = false,
): Promise<UploadedFile[]> {
  const form = new FormData();
  if (privateFiles) form.append('private', 'true');
  // A Gemini chat model also looks at pictures (no local pre-look needed).
  if (model) form.append('model', model);
  files.forEach((f, i) => {
    form.append('files', f, f.name);
    form.append('paths', paths[i] || f.name);
  });
  const res = await fetch(`${getBase()}/v1/chat-files`, {
    method: 'POST',
    headers: authHeaders(),
    body: form,
  });
  if (!res.ok) {
    throw new Error(
      res.status === 404
        ? 'The server is out of date: restart "jarvis serve" after installing the update.'
        : `Upload failed (${res.status})`,
    );
  }
  return (await res.json()).files as UploadedFile[];
}

export interface FileContext {
  /** False when this question isn't about the chat's files. */
  relevant?: boolean;
  /** The vision model looked at an image for this question. */
  looked?: boolean;
  /** Only images were asked about: the vision model's finished answer. */
  answer?: string;
  /** Which vision model answered (shown under the reply). */
  answered_by?: string;
  /** The files this answer is based on (sent back next time as last_ids). */
  used_ids?: string[];
  system: string;
  full: boolean;
  used: number;
  total: number;
  missing: string[];
}

export async function fetchFileContext(
  ids: string[],
  question: string,
  opts: {
    force?: boolean;
    followup?: boolean;
    budgetChars?: number;
    model?: string;
    private?: boolean;
    /** files attached together with this question */
    newIds?: string[];
    /** files the previous answer in this chat used */
    lastIds?: string[];
  } = {},
): Promise<FileContext> {
  const res = await fetch(`${getBase()}/v1/chat-files/context`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      ids,
      question,
      budget_chars: opts.budgetChars ?? 14000,
      force: !!opts.force,
      followup: !!opts.followup,
      model: opts.model ?? '',
      private: !!opts.private,
      ...(opts.newIds ? { new_ids: opts.newIds } : {}),
      ...(opts.lastIds?.length ? { last_ids: opts.lastIds } : {}),
    }),
  });
  if (!res.ok) throw new Error(`Couldn't read the attached files (${res.status})`);
  return res.json();
}

export async function deleteChatFile(id: string): Promise<void> {
  try {
    await fetch(`${getBase()}/v1/chat-files/${id}`, { method: 'DELETE', headers: authHeaders() });
  } catch {
    // removing from the chat is what matters; the server copy is harmless
  }
}

/** Questions that need the server agent's tools (web, code, files on disk).
 * Only real live-information requests: "today" or "right now" on their own
 * are not ("I feel low today" is a feeling, not a news question), and plain
 * maths goes to the exact calculator on the fast path. */
const LIVE = '(news|weather|temperature|price|prices|stock|stocks|score|scores|match|headlines|events|affairs|date|time|rate|rates|gold|petrol|bitcoin|trends?)';
const NEEDS_TOOLS = new RegExp(
  '\\b(search (the )?(web|internet|online|google)|google (it|this|for)|look\\s?up|browse|' +
    `latest ${LIVE}|${LIVE} (today|now|right now|currently)|today'?s ${LIVE}|current ${LIVE}|` +
    'news|weather|stock price|who won|' +
    'run (this|the|my) code|execute (this|the|my)|remind me|schedule (a|an|my)|send (an? )?(email|message)|' +
    'my (calendar|inbox|emails?)|https?:\\/\\/|www\\.)',
  'i',
);

/** Questions whose answer changes with time, so memory isn't good enough:
 * prices, news, results, who holds an office, the latest version. */
const CHANGES = new RegExp(
  '\\b(search (the )?(web|internet|online)|google (it|this|for)|look\\s?up|' +
    `latest|newest|${LIVE} (today|now|right now|currently)|today'?s ${LIVE}|current(ly)? |news\\b|weather|who won|` +
    '(stock|gold|petrol|diesel|silver|bitcoin|share) (price|rate)|price of|release date|' +
    // figures about a country or market that are counted again every month or year
    '(installed capacity|population|gdp|inflation|unemployment|literacy rate|market (share|size|cap)|net worth|per capita|sales|exports?|imports?|statistics|stats)\\b.{0,40}\\b(of|in|for)\\b|' +
    '(compare|comparison|difference between|vs\\.?|versus)\\b.{0,60}\\b(solar|wind|nuclear|coal|energy|power|economy|gdp|population|salary|salaries|fees|cost|prices?|phones?|laptops?|cars?|bikes?|plans?)\\b.{0,40}\\bin (india|tamil nadu|china|the us|usa|america|the uk|japan|the world|20\\d\\d)|' +
    'who(\\s+is|\'s) (the )?(current |present |new )?(cm|chief minister|pm|prime minister|president|vice president|governor|ceo|cto|chairman|captain|coach|minister|mayor|world champion)\\b|' +
    '(in|of|for|since) 202[6-9])',
  'i',
);
// feelings, the clock, and things on this computer are not web questions
const NOT_WEB = /\b(i|i'm|im|am i|my|me)\b|^\W*(what('?s| is) )?(the )?(current )?(date|time|day)\b|\b(code|program|function|error|variable|loop)\b/i;

/** Should this question be looked up on the web, even in normal chat? */
export function needsFreshFacts(text: string): boolean {
  return text.length < 300 && CHANGES.test(text) && !NOT_WEB.test(text);
}

const SAID = '(asked|said|told|talked|spoke|discussed|mentioned|sent|gave|given|shared|chatted|uploaded|answered|explained|wrote|decided|chose|suggested|recommended|promised)';
const SAY = '(ask|say|tell|talk|speak|discuss|mention|send|give|share|chat|create|make|upload|answer|explain|write|decide|choose|suggest|recommend|promise|learn|study)';
const PAST = new RegExp(
  `\\b(did|have|had) (i|we|you|u) (\\w+ )?${SAY}\\b|` +
    `\\b(i|we|you|u)('ve|'d)? ((had|have|just|already|previously|earlier|first|last|also|only) )*${SAID}\\b|` +
    "\\b(do|don'?t|can|did) (you|u) (still )?(remember|recall)\\b|\\bremember (when|what|our)\\b|" +
    '\\b(my|our|your|ur) (very )?(first|last|latest|previous|earlier|second|third|fourth|fifth|\\d+(st|nd|rd|th)) (\\w+ )?(question|message|chat|conversation|query|prompt|answer|reply|request)s?\\b|' +
    '\\b(start|beginning|top|first part) of (this|the|our) (chat|conversation)\\b|' +
    '\\b(this|our|past|previous|last|old|older|earlier|other) (chat|conversation|discussion)s?\\b|\\bchat history\\b|' +
    '\\bhow many (questions|messages|things) (did|have|had|do) (i|we)\\b|' +
    '\\b(naa?n|nee|nee?nga) (\\w+ )?(kett?[ea]n?|sonn?[ea]n?|sonn?inga|sonn?e)\\b|\\bnyabagam\\b|\\bmaine (\\w+ ){0,3}(pucha|poocha|bola|kaha|bataya)\\b|\\byaad hai\\b|' +
    'நான்.{0,30}(கேட்ட|சொன்ன)|(ஞாபகம்|நினைவு|நினைவிரு)|मैंने.{0,30}(पूछ|कह|बताय|बोल)|याद (है|हैं)|' +
    'ഞാൻ.{0,30}(ചോദിച്ച|പറഞ്ഞ)|ഓർമ്മ|నేను.{0,30}(అడిగ|చెప్ప)|గుర్తు|ನಾನು.{0,30}(ಕೇಳಿ|ಹೇಳಿ)|ನೆನಪ',
  'i',
);

/** "What did I ask first?", "do you remember my exam date?": answered from the
 * chats themselves, never from the web. Same rules as server/chat_memory.py. */
export function asksAboutPast(text: string): boolean {
  return text.length < 600 && PAST.test(text);
}

/** Settings > Memory: may Jarvis use this person's earlier chats? */
export function usesMemory(): boolean {
  try {
    return localStorage.getItem('openjarvis-memory-enabled') !== 'false';
  } catch {
    return true;
  }
}

export function needsTools(text: string): boolean {
  return NEEDS_TOOLS.test(text);
}

/** Read every file of a dropped folder (Chrome/Edge drag-and-drop). */
export async function filesFromDrop(items: DataTransferItemList): Promise<{ files: File[]; paths: string[] }> {
  const files: File[] = [];
  const paths: string[] = [];
  type Entry = {
    isFile: boolean;
    isDirectory: boolean;
    name: string;
    fullPath: string;
    file?: (cb: (f: File) => void, err: (e: unknown) => void) => void;
    createReader?: () => { readEntries: (cb: (e: Entry[]) => void, err: (e: unknown) => void) => void };
  };
  const walk = async (entry: Entry): Promise<void> => {
    if (entry.isFile && entry.file) {
      const file = await new Promise<File>((res, rej) => entry.file!(res, rej));
      files.push(file);
      paths.push(entry.fullPath.replace(/^\//, ''));
    } else if (entry.isDirectory && entry.createReader) {
      const reader = entry.createReader();
      // readEntries returns at most 100 at a time
      for (;;) {
        const batch = await new Promise<Entry[]>((res, rej) => reader.readEntries(res, rej));
        if (!batch.length) break;
        for (const child of batch) {
          if (!child.name.startsWith('.')) await walk(child);
        }
      }
    }
  };
  const entries: Entry[] = [];
  for (const item of Array.from(items)) {
    const e = (item as unknown as { webkitGetAsEntry?: () => Entry | null }).webkitGetAsEntry?.();
    if (e) entries.push(e);
  }
  for (const e of entries) await walk(e);
  return { files, paths };
}
