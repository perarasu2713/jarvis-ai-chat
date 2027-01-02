import type { ResearchSource } from '../types';

const CODE = /(```[\s\S]*?(?:```|$)|`[^`\n]*`)/;
const REF = /\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]/g;

/**
 * The sources to list under an answer. Older answers hold source numbers in
 * their text, so only those are listed; newer ones already come filtered.
 */
export function citedSources(text: string, sources: ResearchSource[] | undefined): ResearchSource[] {
  const links = (sources ?? []).filter((s) => s.url);
  const used = new Set<number>();
  text.split(CODE).forEach((part, i) => {
    if (i % 2) return;
    for (const m of part.matchAll(REF)) for (const n of m[1].split(',')) used.add(Number(n));
  });
  const named = links.filter((s) => used.has(s.ref));
  return named.length ? named : links;
}

/** Leave out source numbers like [1][3]: the list below the answer is enough. */
export function hideCitations(text: string): string {
  return text
    .split(CODE)
    .map((part, i) =>
      i % 2
        ? part
        : part
            .replace(/^(?:\[\d{1,2}(?:\s*,\s*\d{1,2})*\](?!\())+[ \t]*/gm, '')
            .replace(/(?:[ \t]*\[\d{1,2}(?:\s*,\s*\d{1,2})*\](?:\(https?:[^\s)]*\))?)+/g, ''),
    )
    .join('');
}

/** What "Copy answer" puts on the clipboard: the answer and its sources. */
export function withSourceList(text: string, sources: ResearchSource[]): string {
  if (!sources.length) return text;
  return `${text}\n\nSources:\n${sources.map((s) => `- ${s.title || s.url}: ${s.url}`).join('\n')}`;
}
