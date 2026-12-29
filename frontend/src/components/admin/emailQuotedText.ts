// Письмо в простом тексте цитирует предыдущее символом «>» в начале строки —
// так делает любой почтовый клиент. Показывать эти стрелки как есть значит
// отдать половину экрана пересказу того, что уже прочитано.
type TextBlock = { quoted: boolean; depth: number; lines: string[] };

export const splitQuotedText = (text: string): TextBlock[] => {
  const blocks: TextBlock[] = [];

  for (const rawLine of text.split(/\r?\n/)) {
    let depth = 0;
    let line = rawLine;
    while (line.startsWith('>')) {
      depth += 1;
      line = line.slice(1).replace(/^ /, '');
    }

    const previous = blocks[blocks.length - 1];
    if (previous && previous.depth === depth) {
      previous.lines.push(line);
    } else {
      blocks.push({ quoted: depth > 0, depth, lines: [line] });
    }
  }

  return blocks
    .map((block) => {
      const lines = [...block.lines];
      while (lines.length > 0 && lines[0].trim() === '') lines.shift();
      while (lines.length > 0 && lines[lines.length - 1].trim() === '') lines.pop();
      return { ...block, lines };
    })
    .filter((block) => block.lines.length > 0);
};
