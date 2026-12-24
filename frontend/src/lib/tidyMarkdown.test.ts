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
});
