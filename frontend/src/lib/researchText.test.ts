import { describe, expect, it } from 'vitest';
import { citedSources, keepMoney, withSourceList } from './researchText';

const sources = [
  { ref: 1, title: 'A', url: 'https://a.org' },
  { ref: 2, title: 'B', url: 'https://b.org' },
  { ref: 3, title: 'C', url: 'https://c.org' },
];

describe('research answers', () => {
  it('lists only the sources that are cited', () => {
    expect(citedSources('Cost fell [3]. Both agree [1, 3].', sources).map((s) => s.ref)).toEqual([1, 3]);
    expect(citedSources('```js\na[2]\n``` nothing', sources)).toEqual([]);
    expect(citedSources('x [1]', undefined)).toEqual([]);
  });
  it('keeps dollar amounts as money, not formulas', () => {
    expect(keepMoney('It costs $14, then $35.')).toBe('It costs \\$14, then \\$35.');
    expect(keepMoney('`$1` and $x+1$')).toBe('`$1` and $x+1$');
  });
  it('copies the sources with the answer', () => {
    expect(withSourceList('Hi [1]', [sources[0]])).toBe('Hi [1]\n\nSources:\n[1] A - https://a.org');
  });
});
