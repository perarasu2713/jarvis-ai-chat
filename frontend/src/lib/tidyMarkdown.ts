/**
 * Small fixes for things models sometimes get wrong, so every answer shows
 * cleanly instead of with raw symbols. Code is left exactly as it is.
 */

const SEP = /^:?-{2,}:?$/;
// what is left of a separator cell when a model slips ("", ":", ":宁")
const BROKEN_SEP = /^:?\S?$/;

const cellsOf = (row: string): string[] =>
  row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
const rowOf = (cells: string[]): string => `| ${cells.join(' | ')} |`;

/** A whole table written on one line -> one row per line (or null). */
function splitFlatTable(line: string): string | null {
  const cells = cellsOf(line);
  const first = cells.findIndex((c) => SEP.test(c));
  if (first < 0) return null;
  let start = first;
  let end = first;
  while (end + 1 < cells.length && SEP.test(cells[end + 1])) end++;
  // a slipped separator cell before the good ones, but not the gap between rows
  while (start > 0 && cells[start - 1] !== '' && BROKEN_SEP.test(cells[start - 1])) start--;
  const width = end - start + 1;
  const header = cells.slice(0, Math.max(0, start - 1));
  if (width < 2 || header.length !== width || cells[start - 1] !== '') return null;
  const rows: string[][] = [];
  let i = end + 1;
  while (i < cells.length) {
    if (cells[i] !== '') return null;
    const row = cells.slice(i + 1, i + 1 + width);
    if (!row.length || row.every((c) => !c)) break;
    while (row.length < width) row.push('');
    rows.push(row);
    i += width + 1;
  }
  return [rowOf(header), rowOf(header.map(() => '---')), ...rows.map(rowOf)].join('\n');
}

function fixTables(text: string): string {
  if (!text.includes('|')) return text;
  const lines = text.split('\n');
  const out: string[] = [];
  lines.forEach((line, n) => {
    const t = line.trim();
    if (!t.startsWith('|')) {
      out.push(line);
      return;
    }
    const cells = cellsOf(t);
    const dashes = cells.filter((c) => SEP.test(c)).length;
    if (dashes && cells.some((c) => /[\p{L}\p{N}]{2}/u.test(c))) {
      const split = splitFlatTable(t);
      if (split) {
        out.push('', ...split.split('\n'));
        return;
      }
    }
    // a separator row with a slipped character, or the wrong number of columns
    const before = lines[n - 1]?.trim() ?? '';
    if (dashes && cells.every((c) => SEP.test(c) || BROKEN_SEP.test(c)) && before.startsWith('|')) {
      const width = cellsOf(before).length;
      if (cells.length !== width || dashes !== cells.length) {
        out.push(rowOf(Array.from({ length: width }, () => '---')));
        return;
      }
    }
    // a table needs an empty line above it
    const prev = out[out.length - 1];
    if (prev !== undefined && prev.trim() && !prev.trim().startsWith('|') && /^\|?[\s:|-]+$/.test(lines[n + 1]?.trim() ?? 'x')) {
      out.push('');
    }
    out.push(line);
  });
  return out.join('\n');
}

/**
 * "$14 and then $35" would be read as a formula between two dollar signs.
 * A dollar sign before a number is money when no formula closes right after.
 */
function keepMoney(text: string): string {
  if (!text.includes('$')) return text;
  return text
    .split('\n')
    .map((line) =>
      line.replace(/(?<![\\$\w])\$(?=\d)([^$\n]*)/g, (all, rest: string, at: number) => {
        const closes = line[at + all.length] === '$' && line[at + all.length + 1] !== '$';
        const words = /[A-Za-z]{3,}[ ,.;]+[A-Za-z]{2,}|[-–—/,.;:)]\s*$|\s$/.test(rest) && !/\\[a-z]/i.test(rest);
        return closes && !words ? all : `\\$${rest}`;
      }),
    )
    .join('\n');
}

const NUMBER_WORDS = ['one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve'];

/** "Step one: mix… / Step two: bake…" (written to be read aloud) -> 1. 2. 3. */
function numberSteps(text: string): string {
  const step = /^[ \t]{0,3}step (one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*[:.,-]\s*(?=\S)/gim;
  if ((text.match(step) ?? []).length < 2) return text;
  return text.replace(step, (_, word: string) => `${NUMBER_WORDS.indexOf(word.toLowerCase()) + 1}. `);
}

function tidyProse(text: string): string {
  let t = text
    // leftovers that mean nothing to a reader
    .replace(/[\u200b\u2060\ufeff\ufffd]/g, '')
    .replace(/[ \t]*【[^】\n]{0,40}】/g, '')
    // formulas written as \( x \) or \[ x \]
    .replace(/\\\[([\s\S]{1,600}?)\\\]/g, (_, f: string) => `\n$$\n${f.trim()}\n$$\n`)
    .replace(/\\\((.{1,300}?)\\\)/g, (_, f: string) => `$${f.trim()}$`)
    // the few HTML tags models mix in
    .replace(/<\/?(?:b|strong)>/gi, '**')
    .replace(/<\/?(?:sup|sub|u|center|font|span)(?:\s[^>\n]*)?>/gi, '')
    .split('\n')
    .map((line) => line.replace(/\s*<br\s*\/?>\s*/gi, line.trim().startsWith('|') ? '; ' : '\n'))
    .join('\n')
    .replace(/&nbsp;/g, ' ');
  if (t.includes('#')) {
    t = t
      //   "## ## Title" / "### ## Title"  -> "## Title"
      .replace(/^([ \t]{0,3})(#{1,6})[ \t]+(?:#{1,6}[ \t]+)+/gm, '$1$2 ')
      //   "**## Title**" -> "## Title"
      .replace(/^([ \t]{0,3})\*\*(#{1,6})[ \t]+(.+?)\*\*[ \t]*$/gm, '$1$2 $3')
      .replace(/^([ \t]{0,3})(#{1,6})[ \t]+\*\*(.+?)\*\*[ \t]*$/gm, '$1$2 $3')
      //   "Intro text. ## Title" (heading glued to a sentence) -> its own line
      .replace(/([.!?:])[ \t]+(#{2,6})[ \t]+(?=\S)/g, '$1\n\n$2 ')
      .replace(/^([ \t]{0,3})(#{2,6})(?=[\p{L}\p{N}])/gmu, '$1$2 ');
  }
  return keepMoney(fixTables(numberSteps(t)));
}

export function tidyMarkdown(text: string): string {
  if (!text) return text;
  return text
    .split(/(```[\s\S]*?(?:```|$))/)
    .map((part, i) => {
      if (i % 2 === 1) return part; // inside a code block
      // `inline code` is set aside, so tables and sentences around it stay whole
      const kept: string[] = [];
      const open = part.replace(/`[^`\n]+`/g, (code) => `\ue000${kept.push(code) - 1}\ue001`);
      return tidyProse(open).replace(/\ue000(\d+)\ue001/g, (_, n: string) => kept[Number(n)]);
    })
    .join('');
}
