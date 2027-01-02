import { describe, expect, it } from 'vitest';
import { tidyMarkdown } from './tidyMarkdown';

describe('tidyMarkdown', () => {
  it('fixes doubled and bolded heading markers', () => {
    expect(tidyMarkdown('## ## Folder Overview')).toBe('## Folder Overview');
    expect(tidyMarkdown('### ## 1. Driver Data')).toBe('### 1. Driver Data');
    expect(tidyMarkdown('**## Summary**')).toBe('## Summary');
    expect(tidyMarkdown('## **Summary**')).toBe('## Summary');
    expect(tidyMarkdown('##Overview')).toBe('## Overview');
    expect(tidyMarkdown('Here it is. ## Overview of files')).toBe('Here it is.\n\n## Overview of files');
  });
  it('leaves good markdown and code alone', () => {
    expect(tidyMarkdown('## Title\ntext #hashtag')).toBe('## Title\ntext #hashtag');
    const code = '```python\n# comment ## not a heading\nx = 1\n```';
    expect(tidyMarkdown(code)).toBe(code);
  });
  it('repairs the table from the "who is safe?" answer', () => {
    const flat = '| Feature | Safe | At risk | | :宁 | :--- | :--- | | Skill | Empathy | Data | | Jobs | Nurses | Clerks |';
    expect(tidyMarkdown(flat).trim()).toBe(
      '| Feature | Safe | At risk |\n| --- | --- | --- |\n| Skill | Empathy | Data |\n| Jobs | Nurses | Clerks |',
    );
    // the slipped separator on its own line
    expect(tidyMarkdown('| A | B |\n| :宁 | :--- |\n| 1 | 2 |')).toBe('| A | B |\n| --- | --- |\n| 1 | 2 |');
  });
  it('leaves good tables alone, also with an empty corner and code', () => {
    for (const t of ['| | Solar | Wind |\n|---|---|---|\n| GW | 180 | 60 |', '| Op | Cost |\n| :--- | ---: |\n| `a[1]` | O(1) |', '| A | B |\n|---|---|\n| - | x |']) {
      expect(tidyMarkdown(t)).toBe(t);
    }
    expect(tidyMarkdown('Here:\n| A | B |\n|---|---|\n| 1 | 2 |')).toBe('Here:\n\n| A | B |\n|---|---|\n| 1 | 2 |');
  });
  it('keeps money as money and formulas as formulas', () => {
    expect(tidyMarkdown('It costs $14, then $35.')).toBe('It costs \\$14, then \\$35.');
    expect(tidyMarkdown('About $5-$10 each')).toBe('About \\$5-\\$10 each');
    for (const f of ['$x+1$', '$5x + 3y$', '$2 \\times 3$', '`$1`', '$$\n5x\n$$']) expect(tidyMarkdown(f)).toBe(f);
    expect(tidyMarkdown('Area \\(\\pi r^2\\) here')).toBe('Area $\\pi r^2$ here');
  });
  it('removes leftovers that mean nothing to a reader', () => {
    expect(tidyMarkdown('Done【4†source】.\u200b One<br>two')).toBe('Done. One\ntwo');
    expect(tidyMarkdown('| a<br>b | c |\n|---|---|')).toBe('| a; b | c |\n|---|---|');
  });

  it('spoken steps become a numbered list on screen', () => {
    expect(tidyMarkdown('Step one: Mix it.\n\nStep two: Bake it.')).toBe('1. Mix it.\n\n2. Bake it.');
    expect(tidyMarkdown('Step one: only one step here.')).toBe('Step one: only one step here.');
    expect(tidyMarkdown('We take step one, then rest.')).toBe('We take step one, then rest.');
  });
});
