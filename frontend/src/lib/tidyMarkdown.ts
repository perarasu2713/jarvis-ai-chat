/**
 * Small fixes for markdown the models sometimes get wrong, so it renders
 * cleanly instead of showing raw symbols:
 *   "## ## Title" / "### ## Title"  -> "## Title"
 *   "**## Title**"                   -> "## Title"
 *   "Intro text. ## Title" (heading glued to a sentence) -> its own line
 * Code blocks are left exactly as they are.
 */
export function tidyMarkdown(text: string): string {
  if (!text || !text.includes('#')) return text;
  const parts = text.split(/(```[\s\S]*?(?:```|$))/);
  return parts
    .map((part, i) => {
      if (i % 2 === 1) return part; // inside a code block
      return part
        .replace(/^([ \t]{0,3})(#{1,6})[ \t]+(?:#{1,6}[ \t]+)+/gm, '$1$2 ')
        .replace(/^([ \t]{0,3})\*\*(#{1,6})[ \t]+(.+?)\*\*[ \t]*$/gm, '$1$2 $3')
        .replace(/^([ \t]{0,3})(#{1,6})[ \t]+\*\*(.+?)\*\*[ \t]*$/gm, '$1$2 $3')
        .replace(/([.!?:])[ \t]+(#{2,6})[ \t]+(?=\S)/g, '$1\n\n$2 ')
        .replace(/^([ \t]{0,3})(#{2,6})(?=[\p{L}\p{N}])/gmu, '$1$2 ');
    })
    .join('');
}
