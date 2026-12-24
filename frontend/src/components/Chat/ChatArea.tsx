import { useRef, useEffect, useState, useCallback } from 'react';
import { useNavigate } from 'react-router';
import { MessageBubble } from './MessageBubble';
import { InputArea } from './InputArea';
import { StreamingDots } from './StreamingDots';
import { useAppStore } from '../../lib/store';
import { setVoiceOptions, useTtsStore } from '../../lib/tts';
import { Database, X, ChevronDown, Loader2, FileText, ScanText, GraduationCap, Calculator } from 'lucide-react';
import { Halo } from '../ui/Halo';
import { useAuth } from '../../lib/auth';
import { listConnectors } from '../../lib/connectors-api';

function getGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

export function ChatArea() {
  const activeId = useAppStore((s) => s.activeId);
  const messages = useAppStore((s) => s.messages);
  const streamState = useAppStore((s) => s.streamState);
  const navigate = useNavigate();
  const selectedModel = useAppStore((s) => s.selectedModel);
  const serverInfo = useAppStore((s) => s.serverInfo);
  const modelLoading = useAppStore((s) => s.modelLoading);
  const deepResearch = useAppStore((s) => s.deepResearch);
  const setCommandPaletteOpen = useAppStore((s) => s.setCommandPaletteOpen);
  const sidebarOpen = useAppStore((s) => s.sidebarOpen);
  const listRef = useRef<HTMLDivElement>(null);
  const firstName = useAuth((s) => s.user?.name.split(/\s+/)[0] || '');
  const shouldAutoScroll = useRef(true);
  const wasStreaming = useRef(false);
  const lastScrollTop = useRef(0);
  const isCurrentChatStreaming = streamState.isStreaming && streamState.conversationId === activeId;

  // Spoken replies are driven from InputArea, which knows whether the
  // question was typed or spoken. This component only makes sure the TTS
  // backend is probed early, so the Speak buttons appear without delay.
  const voiceOutputEnabled = useAppStore((s) => s.settings.voiceOutputEnabled);
  const voiceSpeed = useAppStore((s) => s.settings.voiceSpeed);
  const voiceVolume = useAppStore((s) => s.settings.voiceVolume);
  const voiceGender = useAppStore((s) => s.settings.voiceGender);
  useEffect(() => {
    if (!voiceOutputEnabled) {
      // Turning voice off is a global mute: silence anything in progress.
      useTtsStore.getState().stop();
      return;
    }
    useTtsStore.getState().ensureHealth();
  }, [voiceOutputEnabled]);
  useEffect(() => {
    setVoiceOptions({ speed: voiceSpeed, volume: voiceVolume, gender: voiceGender });
  }, [voiceSpeed, voiceVolume, voiceGender]);
  const currentStreamContent = isCurrentChatStreaming ? streamState.content : '';

  // Check if any data sources are connected
  const [hasConnectedSources, setHasConnectedSources] = useState<boolean | null>(null);
  const [bannerDismissed, setBannerDismissed] = useState(false);

  useEffect(() => {
    listConnectors()
      .then((list) => setHasConnectedSources(list.some((c) => c.connected)))
      .catch(() => setHasConnectedSources(null));
  }, []);

  useEffect(() => {
    // Sending a message always pins the view to the bottom, even if the
    // user had scrolled up to read earlier messages.
    if (isCurrentChatStreaming && !wasStreaming.current) {
      shouldAutoScroll.current = true;
    }
    wasStreaming.current = isCurrentChatStreaming;
    if (shouldAutoScroll.current && listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [messages, currentStreamContent, isCurrentChatStreaming]);

  const handleScroll = () => {
    if (!listRef.current) return;
    const { scrollTop, scrollHeight, clientHeight } = listRef.current;
    const distance = scrollHeight - scrollTop - clientHeight;
    const scrolledUp = scrollTop < lastScrollTop.current;
    lastScrollTop.current = scrollTop;
    if (scrolledUp && distance >= 1) {
      // Any upward scroll away from the bottom stops autoscroll immediately,
      // so streaming content never fights the user (no jitter). Sub-1px
      // upward movement (elastic bounce settling at the bottom) is ignored.
      shouldAutoScroll.current = false;
    } else if (!scrolledUp) {
      // Re-engage when scrolled back to the bottom. < 2 rather than < 1:
      // at fractional zoom levels the at-bottom residual can reach 1px,
      // which would otherwise leave autoscroll permanently disengaged.
      shouldAutoScroll.current = distance < 2;
    }
  };

  const isEmpty = messages.length === 0 && !isCurrentChatStreaming;


  const suggestions = [
    { icon: FileText, title: 'Summarize a document', hint: 'Attach a PDF or Word file', text: 'Summarize this file in clear points', attach: true },
    { icon: ScanText, title: 'Read a screenshot', hint: 'Every line of text, exactly', text: 'Read all the text in this screenshot', attach: true },
    { icon: GraduationCap, title: 'Explain for an exam', hint: 'Structured like a 13-mark answer', text: 'Explain convolutional neural networks for 13 marks', attach: false },
    { icon: Calculator, title: 'Calculate exactly', hint: 'Big numbers, no rounding', text: '234583 * 12345', attach: false },
  ];
  const prefill = (text: string, attach: boolean) =>
    window.dispatchEvent(new CustomEvent('jarvis-prefill', { detail: { text, attach } }));

  return (
    <div className="flex flex-col h-full">
      {/* Top bar: model picker */}
      <div className={`flex items-center justify-between gap-2 pr-3 h-14 shrink-0 ${sidebarOpen ? 'pl-14 md:pl-4' : 'pl-14'}`}>
        <button
          onClick={() => setCommandPaletteOpen(true)}
          className="inline-flex items-center gap-2 h-9 pl-3 pr-2.5 rounded-xl text-sm font-medium cursor-pointer transition-colors min-w-0"
          style={{ color: 'var(--color-text)' }}
          onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--color-bg-secondary)')}
          onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          title={`Change model (${navigator.platform.includes('Mac') ? '⌘' : 'Ctrl'}+K)`}
        >
          {modelLoading && <Loader2 size={14} className="animate-spin" style={{ color: 'var(--color-accent)' }} />}
          <span className="truncate max-w-[46vw]">
            {deepResearch ? 'Deep Research' : selectedModel || serverInfo?.model || 'Choose a model'}
          </span>
          <ChevronDown size={15} style={{ color: 'var(--color-text-tertiary)' }} />
        </button>
      </div>

      {/* Data sources banner */}
      {hasConnectedSources === false && !bannerDismissed && !isEmpty && (
        <div
          className="mx-auto mb-2 flex items-center gap-3 px-4 py-2.5 rounded-xl text-sm shrink-0 w-[calc(100%-2rem)]"
          style={{
            maxWidth: 'var(--chat-max-width)',
            background: 'var(--color-bg-secondary)',
            border: '1px solid var(--color-border-subtle)',
          }}
        >
          <Database size={15} style={{ color: 'var(--color-accent)', flexShrink: 0 }} />
          <span style={{ color: 'var(--color-text-secondary)', flex: 1 }}>
            Connect Gmail, Slack and more to get answers from your own data.
          </span>
          <button
            onClick={() => navigate('/data-sources')}
            className="px-3 h-7 rounded-lg text-xs font-medium cursor-pointer"
            style={{ background: 'var(--color-text)', color: 'var(--color-bg)', border: 'none' }}
          >
            Connect
          </button>
          <button
            onClick={() => setBannerDismissed(true)}
            className="icon-btn"
            style={{ width: 28, height: 28 }}
            aria-label="Dismiss"
          >
            <X size={14} />
          </button>
        </div>
      )}
      <div
        ref={listRef}
        onScroll={handleScroll}
        className="flex-1 overflow-y-auto"
      >
        {isEmpty ? (
          <div className="flex flex-col items-center justify-end h-full px-4 pb-8 text-center">
            <Halo size={52} title="Jarvis" />
            <h1 className="welcome-title mt-6">
              {getGreeting()}
              {firstName ? `, ${firstName}` : ''}
            </h1>
            <p className="mt-2 text-base" style={{ color: 'var(--color-text-secondary)' }}>
              Ask anything, or drop in a file or screenshot.
            </p>
          </div>
        ) : (
          <div className="max-w-[var(--chat-max-width)] mx-auto px-4 pt-2 pb-8">
            {messages.map((msg, i) => {
              const isLastAssistant =
                i === messages.length - 1 && msg.role === 'assistant';
              return (
                <MessageBubble
                  key={msg.id}
                  message={msg}
                  isLive={isLastAssistant && isCurrentChatStreaming}
                />
              );
            })}
            {(() => {
              if (!isCurrentChatStreaming || streamState.content !== '') return null;
              // For research messages the ResearchTimeline handles its own
              // pre-content loading state — suppress the generic dots.
              const last = messages[messages.length - 1];
              if (last?.role === 'assistant' && last.isResearch) return null;
              return (
                <div className="flex justify-start mb-4">
                  <StreamingDots phase={streamState.phase} />
                </div>
              );
            })()}
          </div>
        )}
      </div>
      <InputArea />
      {/* Welcome screen: suggestions under the composer, which sits mid-page */}
      {isEmpty && (
        <div className="flex-[0.85] min-h-0 overflow-y-auto px-4">
          <div
            className="mx-auto grid grid-cols-1 sm:grid-cols-2 gap-1 pt-1"
            style={{ maxWidth: 'var(--chat-max-width)' }}
          >
            {suggestions.map((sg) => (
              <button key={sg.title} className="suggestion" onClick={() => prefill(sg.text, sg.attach)}>
                <sg.icon size={18} className="mt-0.5 shrink-0" style={{ color: 'var(--color-accent)' }} />
                <span>
                  <strong>{sg.title}</strong>
                  {sg.hint}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
