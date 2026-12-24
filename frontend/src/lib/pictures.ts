// Picture making: ask the server whether a message asks for a picture, make
// it, and turn the result into the reply's markdown.
import { getBase, authHeaders } from './api';

export interface MadePicture {
  id: string;
  url: string;
  width: number;
  height: number;
  engine: string;
  score: number;
}

export interface PictureResult {
  status: 'ok' | 'not_image' | 'refused' | 'failed';
  message: string;
  title: string;
  prompt: string;
  shape: string;
  engine: string;
  pictures: MadePicture[];
  seconds: number;
}

const PIC_URL = /\/v1\/images\/([a-f0-9]{16})\b/g;

/** Pictures in a message, in order. */
export function picturesIn(text: string): string[] {
  return Array.from((text || '').matchAll(PIC_URL), (m) => m[1]);
}

/** The last picture in the recent replies (what "make it blue" changes). */
export function lastPicture(messages: { role: string; content: string }[]): string | undefined {
  const recent = messages.filter((m) => m.role === 'assistant').slice(-3).reverse();
  for (const m of recent) {
    const ids = picturesIn(m.content);
    if (ids.length) return ids[ids.length - 1];
  }
  return undefined;
}

export async function asksForPicture(text: string, afterPicture: boolean): Promise<boolean> {
  try {
    const q = new URLSearchParams({ q: text.slice(0, 2000), after_picture: String(afterPicture) });
    const res = await fetch(`${getBase()}/v1/images/wants?${q}`, { headers: authHeaders() });
    if (!res.ok) return false;
    return !!(await res.json()).picture;
  } catch {
    return false;
  }
}

export async function makePictures(
  request: string,
  previousId: string | undefined,
  signal?: AbortSignal,
): Promise<PictureResult> {
  const res = await fetch(`${getBase()}/v1/images/generate`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ request, previous_id: previousId ?? null }),
    signal,
  });
  if (!res.ok) throw new Error(`Couldn't make the picture (${res.status})`);
  return res.json();
}

/** The reply shown in the chat for a finished picture request. */
export function pictureReply(r: PictureResult): string {
  if (r.status === 'refused') return r.message || "I can't make that picture.";
  if (r.status === 'failed') {
    const why = (r.message || '').split(/;\s*/).filter(Boolean);
    return (
      "I couldn't make the picture right now. Please try again in a minute." +
      (why.length ? `\n\nWhat each picture service said:\n${why.map((w) => `- ${w}`).join('\n')}` : '')
    );
  }
  const title = (r.title || 'Your picture').replace(/[[\]()*_`]/g, '');
  const pics = r.pictures.map((p, i) => `![${title}${r.pictures.length > 1 ? ` ${i + 1}` : ''}](${p.url})`);
  const n = r.pictures.length;
  return `${pics.join('\n\n')}\n\nHere ${n > 1 ? `are ${n} pictures` : 'is your picture'}: **${title}**.`;
}
