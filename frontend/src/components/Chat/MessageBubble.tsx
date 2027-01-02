import { tidyMarkdown } from '../../lib/tidyMarkdown';
import { memo, useState, useMemo } from 'react';
import ReactMarkdown from 'react-markdown';
import rehypeHighlight from 'rehype-highlight';
import rehypeKatex from 'rehype-katex';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import 'katex/dist/katex.min.css';
import { Copy, Check, FileText, Download, Maximize2 } from 'lucide-react';
import { AudioPlayer } from './AudioPlayer';
import { ToolCallCard } from './ToolCallCard';
import { ResearchSources } from './ResearchSources';
import { ResearchTimeline } from './ResearchTimeline';
import { citedSources, hideCitations, withSourceList } from '../../lib/researchText';
import { Halo } from '../ui/Halo';
import { SpeakMessageButton } from './SpeakMessageButton';
import type { ChatMessage } from '../../types';
import { stripThinkTags } from '../../lib/message-text';

interface Props {
  message: ChatMessage;
  isLive?: boolean;
}

function getTextContent(node: any): string {
  if (typeof node === 'string' || typeof node === 'number') {
    return String(node);
  }
  if (Array.isArray(node)) {
    return node.map(getTextContent).join('');
  }
  if (node?.props?.children) {
    return getTextContent(node.props.children);
  }
  return '';
}

// Each block picks its own direction from its first strong character, so an
// Arabic paragraph next to English text renders right-to-left with its
// punctuation in place. Code blocks explicitly stay left-to-right.
const AUTO_DIR_TAGS = ['p', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'th', 'td'] as const;

const autoDirComponents = Object.fromEntries(
  AUTO_DIR_TAGS.map((Tag) => [
    Tag,
    ({ node: _node, ...props }: any) => <Tag dir="auto" {...props} />,
  ]),
);

// no guessing of a language: it put wrong names above diagrams
const REHYPE: any[] = [[rehypeHighlight, { detect: false }], rehypeKatex];

// diagrams and plain text need no language name above them
const PLAIN = new Set(['', 'text', 'txt', 'plain', 'plaintext', 'none', 'ascii', 'diagram']);

function CodeBlockPre({ children, ...props }: any) {
  const [copied, setCopied] = useState(false);
  const codeElement = Array.isArray(children) ? children[0] : children;
  const className = codeElement?.props?.className || '';
  const match = /language-([\w-]+)/.exec(className);
  const lang = match ? match[1] : '';
  const code = getTextContent(codeElement?.props?.children).replace(/\n$/, '');

  const handleCopy = () => {
    navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div
      className="code-block-wrapper relative my-4"
      dir="ltr"
      style={{ borderRadius: 'var(--radius-lg)', overflow: 'hidden', border: '1px solid var(--color-border)' }}
    >
      <div
        className="flex items-center justify-between pl-4 pr-2 py-1.5 text-xs"
        style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', borderBottom: '1px solid var(--color-border-subtle)' }}
      >
        <span>{PLAIN.has(lang) ? '' : lang}</span>
        <button
          onClick={handleCopy}
          className="flex items-center gap-1 px-2 py-0.5 rounded transition-colors cursor-pointer"
          style={{ color: 'var(--color-text-tertiary)' }}
          onMouseEnter={(e) => (e.currentTarget.style.color = 'var(--color-text-secondary)')}
          onMouseLeave={(e) => (e.currentTarget.style.color = 'var(--color-text-tertiary)')}
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre {...props} style={{ margin: 0, borderRadius: 0 }}>
        {children}
      </pre>
    </div>
  );
}

function CopyMessageButton({ content }: { content: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    navigator.clipboard.writeText(content);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <button
      onClick={handleCopy}
      className="icon-btn opacity-60 group-hover:opacity-100 focus-visible:opacity-100 transition-opacity"
      style={{ width: 28, height: 28 }}
      title="Copy answer"
      aria-label="Copy answer"
    >
      {copied ? <Check size={14} /> : <Copy size={14} />}
    </button>
  );
}

/** A picture in a reply (made by Jarvis): rounded, with open and download. */
function ChatImage({ src, alt }: { src?: string; alt?: string }) {
  const [failed, setFailed] = useState(false);
  if (!src) return null;
  const made = /\/v1\/images\/[a-f0-9]{16}$/.test(src);
  if (failed) {
    return <span className="text-sm opacity-70">(This picture is no longer available.)</span>;
  }
  return (
    <span className="not-prose my-3 block w-fit max-w-full">
      <a href={src} target="_blank" rel="noopener noreferrer" className="group relative block">
        <img
          src={src}
          alt={alt || 'Picture'}
          loading="lazy"
          onError={() => setFailed(true)}
          className="block h-auto max-h-[70vh] w-auto max-w-full sm:max-w-[640px] rounded-xl border border-[var(--color-border,rgba(127,127,127,.25))] object-contain"
        />
      </a>
      {made && (
        <span className="mt-1.5 flex gap-3 text-xs opacity-80">
          <a href={src} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 hover:underline">
            <Maximize2 size={13} /> Open full size
          </a>
          <a href={src} download={`${(alt || 'jarvis-picture').replace(/[^\p{L}\p{N} _-]/gu, '').trim() || 'jarvis-picture'}.jpg`} className="inline-flex items-center gap-1 hover:underline">
            <Download size={13} /> Download
          </a>
        </span>
      )}
    </span>
  );
}

function Bubble({ message, isLive = false }: Props) {
  const isUser = message.role === 'user';

  const cleanContent = useMemo(() => {
    const text = stripThinkTags(message.content);
    return tidyMarkdown(message.isResearch ? hideCitations(text) : text);
  }, [message.content, message.isResearch]);

  const cited = useMemo(
    () => citedSources(message.content, message.researchSources),
    [message.content, message.researchSources],
  );

  if (isUser) {
    return (
      <div className="flex flex-col items-end mb-6 gap-1.5">
        {message.attachments && message.attachments.length > 0 && (
          <div className="flex flex-wrap justify-end gap-1 max-w-[85%]">
            {message.attachments.map((a, i) => (
              <span
                key={`${a.name}-${i}`}
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] max-w-[240px]"
                style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border-subtle)' }}
                title={a.kind ? `${a.name} (${a.kind})` : a.name}
              >
                <FileText size={11} className="shrink-0" />
                <span className="truncate">{a.name}</span>
              </span>
            ))}
          </div>
        )}
        <div
          dir="auto"
          className="max-w-[80%] px-4 py-2.5 text-[15px] leading-relaxed"
          style={{
            background: 'var(--color-user-bubble)',
            color: 'var(--color-user-bubble-text)',
            borderRadius: '1.25rem',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
          }}
        >
          {message.content}
        </div>
      </div>
    );
  }

  return (
    <div className="group mb-8 flex gap-4">
      <div className="pt-1 shrink-0 hidden sm:block">
        <Halo size={24} active={isLive} />
      </div>
      <div className="min-w-0 flex-1">
      {/* Deep Research timeline (steps + status) */}
      {isLive && (message.isResearch || (message.researchTraces && message.researchTraces.length > 0)) && (
        <ResearchTimeline
          traces={message.researchTraces ?? []}
          isLive={isLive}
          hasContent={cleanContent.length > 0}
        />
      )}

      {/* Tool calls */}
      {message.toolCalls && message.toolCalls.length > 0 && (
        <div className="mb-3 flex flex-col gap-2">
          {message.toolCalls.map((tc) => (
            <ToolCallCard key={tc.id} toolCall={tc} />
          ))}
        </div>
      )}

      {/* Audio player (e.g. morning digest) */}
      {message.audio?.url && <AudioPlayer src={message.audio.url} />}

      {/* Assistant message */}
      {cleanContent && (
        <div className="prose max-w-none">
          <ReactMarkdown
            remarkPlugins={[remarkGfm, remarkMath]}
            rehypePlugins={REHYPE}
            components={{
              ...autoDirComponents,
              pre: CodeBlockPre,
              img: ChatImage,
            }}
          >
            {cleanContent}
          </ReactMarkdown>
        </div>
      )}
      {!isLive && <ResearchSources sources={cited} />}

      {/* Footer: copy + read aloud + x-ray */}
      <div className="flex items-center gap-2 mt-1.5">
        <CopyMessageButton content={withSourceList(cleanContent, cited)} />
        {!isUser && !isLive && (
          <SpeakMessageButton messageId={message.id} content={cleanContent} />
        )}
      </div>
      </div>
    </div>
  );
}

/** A finished message is drawn once: in a long chat, redrawing every earlier
 * answer for each new word made the page slow. */
export const MessageBubble = memo(Bubble, (before, after) => {
  const a = before.message;
  const b = after.message;
  return (
    !before.isLive &&
    !after.isLive &&
    a.id === b.id &&
    a.content === b.content &&
    a.audio?.url === b.audio?.url &&
    a.toolCalls?.length === b.toolCalls?.length &&
    a.researchTraces?.length === b.researchTraces?.length &&
    a.researchSources?.length === b.researchSources?.length &&
    a.attachments?.length === b.attachments?.length
  );
});
