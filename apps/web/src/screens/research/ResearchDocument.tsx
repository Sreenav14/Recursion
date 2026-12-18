import type { ReactNode } from "react";

export function codePreview(source: string, language: string) {
  if (!/^(py|python|js|javascript|mjs|ts|tsx|typescript|json)$/i.test(language)) return source;
  const tokens = source.split(/("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\b(?:import|from|export|function|def|class|const|let|if|else|return|for|await|async|assert|raise|true|false|null|None|True|False)\b)/g);
  return tokens.map((token, index) => index % 2 === 0 ? token :
    <span key={index} className={token.startsWith('"') || token.startsWith("'") ? "text-positive" : "text-brand"}>{token}</span>);
}

// A deliberately small, safe document grammar. Generated text is never HTML
// or JavaScript, and external links are handled by the evidence inspector.
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/g).map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4)
      return <strong key={index}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2)
      return <code key={index} className="rounded bg-raised px-1 text-[0.9em]">{part.slice(1, -1)}</code>;
    return part;
  });
}

function cells(line: string) {
  return line.trim().replace(/^\||\|$/g, "").split("|").map(value => value.trim());
}

function tableStarts(lines: string[], index: number) {
  if (!lines[index]?.includes("|") || !lines[index + 1]?.includes("|")) return false;
  const headers = cells(lines[index] ?? "");
  const separators = cells(lines[index + 1] ?? "");
  return headers.length > 1 && headers.length === separators.length &&
    separators.every(value => /^:?-{3,}:?$/.test(value));
}

const listItem = /^ {0,3}([-+*]|\d+[.)])\s+(.+)$/;
const heading = /^ {0,3}(#{1,6})\s+(.+)$/;

function startsBlock(lines: string[], index: number) {
  const line = lines[index] ?? "";
  return !line.trim() || line.trim().startsWith("```") || line.trim() === "$$" ||
    line.trim() === "\\[" || heading.test(line) || listItem.test(line) ||
    line.trimStart().startsWith("> ") || tableStarts(lines, index);
}

export function ResearchDocument({ content }: { content: string }) {
  const lines = content.replace(/\r\n?/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  for (let index = 0; index < lines.length;) {
    const start = index;
    const line = lines[index] ?? "";
    const trimmed = line.trim();
    if (!trimmed) { index++; continue; }
    if (trimmed.startsWith("```")) {
      const code: string[] = [];
      const language = trimmed.slice(3).trim();
      index++;
      while (index < lines.length && !(lines[index] ?? "").trim().startsWith("```")) code.push(lines[index++] ?? "");
      if (index < lines.length) index++;
      blocks.push(<figure key={start} className="grid min-w-0 gap-1">
        {language && <figcaption className="text-xs text-muted">{language}</figcaption>}
        <pre tabIndex={0} aria-label="Source code" className="overflow-x-auto rounded-md border border-line bg-bg p-3 text-sm"><code>{codePreview(code.join("\n"), language)}</code></pre>
      </figure>);
      continue;
    }
    if (trimmed === "$$" || trimmed === "\\[") {
      const end = trimmed === "$$" ? "$$" : "\\]";
      const equation: string[] = [];
      index++;
      while (index < lines.length && (lines[index] ?? "").trim() !== end) equation.push(lines[index++] ?? "");
      if (index < lines.length) index++;
      blocks.push(<figure key={start} className="grid min-w-0 gap-1">
        <figcaption className="text-xs text-muted">Equation · LaTeX source</figcaption>
        <pre tabIndex={0} aria-label="Equation source" className="overflow-x-auto rounded-md bg-bg p-3 text-sm"><code>{equation.join("\n")}</code></pre>
      </figure>);
      continue;
    }
    const title = heading.exec(line);
    if (title) {
      const Heading = (title[1] ?? "").length <= 2 ? "h3" : "h4";
      blocks.push(<Heading key={start} className="mt-2 font-semibold text-ink">{inline(title[2] ?? "")}</Heading>);
      index++;
      continue;
    }
    if (tableStarts(lines, index)) {
      const headers = cells(line);
      const rows: string[][] = [];
      index += 2;
      while (index < lines.length && (lines[index] ?? "").includes("|")) {
        const row = cells(lines[index] ?? "");
        if (row.length !== headers.length) break;
        rows.push(row);
        index++;
      }
      blocks.push(<div key={start} className="table-scroll" role="region" aria-label="Research comparison table" tabIndex={0}>
        <table className="studio-table">
          <thead className="border-b border-line"><tr>{headers.map((value, i) =>
            <th key={i} scope="col" className="p-2">{inline(value)}</th>)}</tr></thead>
          <tbody>{rows.map((row, i) => <tr key={i} className="border-b border-line">
            {row.map((value, j) => <td key={j} className="p-2 align-top">{inline(value)}</td>)}
          </tr>)}</tbody>
        </table>
      </div>);
      continue;
    }
    const item = listItem.exec(line);
    if (item) {
      const ordered = /^\d/.test(item[1] ?? "");
      const List = ordered ? "ol" : "ul";
      const items: string[] = [];
      for (; index < lines.length; index++) {
        const next = listItem.exec(lines[index] ?? "");
        if (!next || /^\d/.test(next[1] ?? "") !== ordered) break;
        items.push(next[2] ?? "");
      }
      blocks.push(<List key={start} className={"ml-5 grid gap-1 " + (ordered ? "list-decimal" : "list-disc")}>
        {items.map((value, i) => <li key={i}>{inline(value)}</li>)}
      </List>);
      continue;
    }
    if (trimmed.startsWith("> ")) {
      const quote: string[] = [];
      while (index < lines.length && (lines[index] ?? "").trimStart().startsWith("> "))
        quote.push((lines[index++] ?? "").trimStart().slice(2));
      blocks.push(<blockquote key={start} className="border-l-2 border-line pl-3 text-muted">{inline(quote.join("\n"))}</blockquote>);
      continue;
    }
    const paragraph = [line];
    index++;
    while (index < lines.length && !startsBlock(lines, index)) paragraph.push(lines[index++] ?? "");
    blocks.push(<p key={start} className="whitespace-pre-line">{inline(paragraph.join("\n"))}</p>);
  }
  return <article className="grid min-w-0 gap-3 break-words leading-relaxed" aria-label="Research document">{blocks}</article>;
}
