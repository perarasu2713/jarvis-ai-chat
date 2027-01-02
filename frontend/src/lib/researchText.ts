import type { ResearchSource } from '../types';

/** The sources an answer really cites, in order of their numbers. */
export function citedSources(text: string, sources: ResearchSource[] | undefined): ResearchSource[] {
  if (!sources?.length) return [];
  const used = new Set<number>();
  for (const m of text.replace(/```[\s\S]*?(?:```|$)/g, '').matchAll(/\[(\d+(?:\s*,\s*\d+)*)\]/g)) {
    for (const n of m[1].split(',')) used.add(Number(n));
  }
  return sources.filter((s) => s.url && used.has(s.ref));
}

/**
 * "$14 per 1,000 and $35" would be read as a formula between two dollar
 * signs. In researched answers a dollar sign before a digit is money.
 */
export function keepMoney(text: string): string {
  return text
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/)
    .map((part, i) => (i % 2 ? part : part.replace(/(^|[^\\$])\$(?=\d)/g, '$1\\$')))
    .join('');
}

/** What "Copy answer" puts on the clipboard: the answer and its sources. */
export function withSourceList(text: string, sources: ResearchSource[]): string {
  if (!sources.length) return text;
  return `${text}\n\nSources:\n${sources.map((s) => `[${s.ref}] ${s.title || s.url} - ${s.url}`).join('\n')}`;
}
