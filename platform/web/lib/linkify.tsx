import { Fragment, type ReactNode } from "react";

const URL_PATTERN = /(https?:\/\/[^\s]+|www\.[^\s]+)/gi;

function trimUrlEdges(value: string) {
  return value.replace(/^[<(«"'[\]]+|[.,;:!?\u060C\u061B\])"'»«\]]+$/gu, "");
}

export function linkifyMessageText(text: string): ReactNode {
  if (!text || !URL_PATTERN.test(text)) {
    URL_PATTERN.lastIndex = 0;
    return text;
  }
  URL_PATTERN.lastIndex = 0;

  const parts: ReactNode[] = [];
  let lastIndex = 0;
  let key = 0;

  for (const match of text.matchAll(URL_PATTERN)) {
    const index = match.index ?? 0;
    const token = trimUrlEdges(match[0]);
    if (!token) continue;
    if (index > lastIndex) {
      parts.push(text.slice(lastIndex, index));
    }
    let href = token;
    if (/^www\./i.test(href)) href = `https://${href}`;
    parts.push(
      <a
        key={`link-${key++}`}
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        className="chat-link"
        dir="ltr"
      >
        {token}
      </a>
    );
    lastIndex = index + match[0].length;
  }

  if (lastIndex < text.length) {
    parts.push(text.slice(lastIndex));
  }
  if (!parts.length) return text;

  return (
    <>
      {parts.map((part, i) => (
        <Fragment key={i}>{part}</Fragment>
      ))}
    </>
  );
}