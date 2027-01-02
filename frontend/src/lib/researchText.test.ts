import { describe, expect, it } from 'vitest';
import { citedSources, hideCitations, withSourceList } from './researchText';

const sources = [
  { ref: 1, title: 'A', url: 'https://a.org' },
  { ref: 2, title: 'B', url: 'https://b.org' },
  { ref: 3, title: 'C', url: 'https://c.org' },
];

describe('research answers', () => {
  it('older answers list the sources they cite, newer ones all they were given', () => {
    expect(citedSources('Cost fell [3]. Both agree [1, 3].', sources).map((s) => s.ref)).toEqual([1, 3]);
    expect(citedSources('No numbers here. `a[2]`', sources)).toHaveLength(3);
    expect(citedSources('x [1]', undefined)).toEqual([]);
  });
  it('shows no source numbers', () => {
    expect(hideCitations('Solar leads [2][3][7]. Wind is next [1].')).toBe('Solar leads. Wind is next.');
    expect(hideCitations('| 85 GW [2](https://x.org/a) | 63 GW [1, 2] |')).toBe('| 85 GW | 63 GW |');
    expect(hideCitations('Use `a[1]` and\n```\nb[2]\n```')).toBe('Use `a[1]` and\n```\nb[2]\n```');
  });
  it('copies the sources with the answer', () => {
    expect(withSourceList('Hi', [sources[0]])).toBe('Hi\n\nSources:\n- A: https://a.org');
  });
});
