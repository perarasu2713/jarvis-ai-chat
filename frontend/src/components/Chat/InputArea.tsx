import { shrinkImage } from '../../lib/shrinkImage';
import { isFolderUpload, relPath, uploadFolder, type FolderPick } from '../../lib/folderUpload';
import { useState, useRef, useCallback, useEffect } from 'react';
import { ArrowUp, Square, Paperclip, Search, FolderUp, X, Loader2, AlertTriangle, Zap, FileText, Lock, Folder } from 'lucide-react';
import { toast } from 'sonner';
import { useAppStore, generateId } from '../../lib/store';
import { streamChat, streamResearch } from '../../lib/sse';
import { asksForPicture, lastPicture, makePictures, pictureReply } from '../../lib/pictures';
import { fetchSavings, getBase } from '../../lib/api';
import { listConnectors, getSyncStatus } from '../../lib/connectors-api';
import { serializeToolCallArguments } from '../../lib/tool-call';
import {
  audioFromCompletionChunk,
  engineFromCompletionChunk,
  resolveChatEngine,
} from '../../lib/chat-telemetry';
import { MicButton } from './MicButton';
import { useSpeech } from '../../hooks/useSpeech';
import { useAuth } from '../../lib/auth';
import { useTtsStore } from '../../lib/tts';
import { shouldSpeakReply } from '../../lib/voice-policy';
import { asksToReplayLast, asksToSpeak, detectTextLang, requestedLang } from '../../lib/voiceLang';
import { VoiceLanguagePicker } from './VoiceLanguagePicker';
import {
  NEW_CHAT,
  deleteChatFile,
  fetchFileContext,
  filesFromDrop,
  asksAboutPast, needsFreshFacts, usesMemory, needsTools,
  uploadChatFiles,
  useAttachments,
  type Attachment,
  folderApi,
  localFolderAvailable,
  readLocalFolder,
} from '../../lib/chatFiles';
import type {
  ChatMessage,
  MessageTelemetry,
  ResearchSearchTrace,
  ResearchSource,
  TokenUsage,
  ToolCallInfo,
} from '../../types';

// While Deep Research is toggled on, poll connected sources for sync
// progress so we can surface "Searching over N items — sync in progress"
// next to the toggle. Polling is gated on `enabled` so toggling DR off
// stops the network chatter immediately.
function useResearchCorpusSync(enabled: boolean): {
  syncing: boolean;
  itemsSynced: number;
} {
  const [state, setState] = useState({ syncing: false, itemsSynced: 0 });

  useEffect(() => {
    if (!enabled) {
      setState({ syncing: false, itemsSynced: 0 });
      return;
    }
    let cancelled = false;

    const poll = async () => {
      try {
        const list = await listConnectors();
        const connected = list.filter((c) => c.connected);
        if (connected.length === 0) {
          if (!cancelled) setState({ syncing: false, itemsSynced: 0 });
          return;
        }
        const results = await Promise.all(
          connected.map(async (c) => {
            try {
              return await getSyncStatus(c.connector_id);
            } catch {
              return null;
            }
          }),
        );
        let syncing = false;
        let itemsSynced = 0;
        for (const r of results) {
          if (!r) continue;
          if (r.state === 'syncing') syncing = true;
          itemsSynced += r.items_synced ?? 0;
        }
        if (!cancelled) setState({ syncing, itemsSynced });
      } catch {
        // Network blip — leave previous state intact.
      }
    };

    poll();
    const interval = setInterval(poll, 5000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [enabled]);

  return state;
}

export function InputArea() {
  const [input, setInput] = useState('');
  // True while the text in the box came from the microphone. Editing the
  // transcript (to fix a misheard word) keeps it a voice question; clearing
  // the box resets it. Only voice questions get spoken replies by default.
  const voiceInputRef = useRef(false);
  /** language the last spoken question was in */
  const voiceLangRef = useRef('');
  /** sendMessage, for the microphone (defined further down) */
  const sendRef = useRef<(text?: string, spokenLang?: string) => void>(() => {});
  const ttsState = useTtsStore((s) => s.state);
  const stopSpeaking = useTtsStore((s) => s.stop);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const activeId = useAppStore((s) => s.activeId);
  const selectedModel = useAppStore((s) => s.selectedModel);
  const streamState = useAppStore((s) => s.streamState);
  const messages = useAppStore((s) => s.messages);
  const speechEnabled = useAppStore((s) => s.settings.speechEnabled);
  const maxTokens = useAppStore((s) => s.settings.maxTokens);
  const temperature = useAppStore((s) => s.settings.temperature);
  const createConversation = useAppStore((s) => s.createConversation);
  const addMessage = useAppStore((s) => s.addMessage);
  const updateLastAssistant = useAppStore((s) => s.updateLastAssistant);
  const setStreamState = useAppStore((s) => s.setStreamState);
  const resetStream = useAppStore((s) => s.resetStream);
  const modelLoading = useAppStore((s) => s.modelLoading);
  const isOwner = useAuth((s) => s.user?.is_owner ?? true);
  const deepResearch = useAppStore((s) => s.deepResearch);
  const setDeepResearch = useAppStore((s) => s.setDeepResearch);
  const corpusSync = useResearchCorpusSync(deepResearch && isOwner);
  // ── attachments (files, folders, photos) ──
  const chatKey = activeId || NEW_CHAT;
  const allAttachments = useAttachments((s) => s.byChat[chatKey]) || [];
  // Chips above the box are only files not sent yet; sent files live in the
  // chat (shown on the message) and are used when a question is about them.
  const attachments = allAttachments.filter((a) => !a.announced);
  // Per chat: did the last question use the files? (short follow-ups too)
  // which files the last answer in each chat used (follow-ups mean those);
  // kept for this visit and in sessionStorage across reloads
  const usedFilesRef = useRef<Record<string, string[]>>(
    (() => {
      try {
        return JSON.parse(sessionStorage.getItem('openjarvis-last-files') || '{}');
      } catch {
        return {};
      }
    })(),
  );
  const fileInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);
  // Jarvis runs on this computer: its server can read folders from disk
  // (works for OneDrive files the browser can't open)
  const [diskFolders, setDiskFolders] = useState(false);
  useEffect(() => {
    void localFolderAvailable().then(setDiskFolders);
  }, []);
  const [dragging, setDragging] = useState(false);
  // ⚡ Fast: plain questions skip the server agent's tool loop (much shorter
  // prompt). Questions that need tools (web, code...) still use the agent.
  const [fast, setFast] = useState<boolean>(() => {
    try {
      return localStorage.getItem('openjarvis-fast') !== 'off';
    } catch {
      return true;
    }
  });
  // 🔒 Private: attached files and pictures stay on this computer (local
  // models only). Off: the fast cloud models (Gemini, NVIDIA) may read them.
  const onCloud = useAuth((s) => !!s.config?.cloud);
  const [privateChoice, setPrivateFiles] = useState<boolean>(() => {
    try {
      // off unless the user turned it on (speed first; on = files stay local)
      return localStorage.getItem('openjarvis-private-v2') === 'on';
    } catch {
      return false;
    }
  });
  const privateFiles = privateChoice && !onCloud;
  const privateRef = useRef(privateFiles);
  useEffect(() => {
    privateRef.current = privateFiles;
  }, [privateFiles]);
  const togglePrivate = () => {
    setPrivateFiles((p) => {
      try {
        localStorage.setItem('openjarvis-private-v2', p ? 'off' : 'on');
      } catch {
        // ignore
      }
      return !p;
    });
  };
  const hasMessages = useAppStore((st) => st.messages.length > 0);

  // Welcome-screen suggestions fill the composer (and can open the file picker).
  useEffect(() => {
    const onPrefill = (e: Event) => {
      const detail = (e as CustomEvent<{ text: string; attach?: boolean }>).detail;
      if (!detail) return;
      setInput(detail.text);
      requestAnimationFrame(() => textareaRef.current?.focus());
      if (detail.attach) fileInputRef.current?.click();
    };
    window.addEventListener('jarvis-prefill', onPrefill);
    return () => window.removeEventListener('jarvis-prefill', onPrefill);
  }, []);

  const toggleFast = () => {
    setFast((f) => {
      try {
        localStorage.setItem('openjarvis-fast', f ? 'off' : 'on');
      } catch {
        // ignore
      }
      return !f;
    });
  };

  /** The folder window on this computer; Jarvis reads the folder from disk. */
  const addDiskFolder = useCallback(async () => {
    const store = useAttachments.getState();
    const key = generateId();
    store.add(chatKey, [{ key, name: 'Folder', kind: 'folder', status: 'uploading', detail: 'Choose a folder in the window that opened…' }]);
    try {
      const r = await readLocalFolder();
      if (r.cancelled || !r.id) {
        store.remove(chatKey, key);
        return;
      }
      store.update(chatKey, key, {
        status: 'ready',
        id: r.id,
        name: r.name || 'Folder',
        kind: 'folder',
        chars: r.chars,
        detail: `${r.read ?? 0} files ready`,
        warning: r.unreadable ? `${r.unreadable} file(s) had no readable text.` : r.warning || undefined,
        info:
          `${r.read ?? 0} files read from this computer.` +
          (r.skipped ? ` ${r.skipped} not needed for answers (build output, caches, .git, binaries, pictures); they are still listed in the folder tree.` : ''),
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Couldn't read the folder";
      store.remove(chatKey, key);
      toast.error(msg, {
        duration: 12000,
        action: { label: 'Choose in the browser', onClick: () => folderInputRef.current?.click() },
      });
    }
  }, [chatKey]);

  /** One folder = one item: junk left out, files read one by one and sent in parts. */
  const addFolder = useCallback(
    async (picks: FolderPick[]) => {
      const store = useAttachments.getState();
      const name = picks[0].path.split('/')[0];
      const key = generateId();
      store.add(chatKey, [{ key, name, kind: 'folder', status: 'uploading', detail: `Checking ${picks.length} files…` }]);
      try {
        const r = await uploadFolder(picks, folderApi, (text) => store.update(chatKey, key, { detail: text }));
        const problems = [
          r.unreadable ? `${r.unreadable} file(s) couldn't be opened (if the folder is in OneDrive, right-click it and choose "Always keep on this device")` : '',
          r.failedParts ? `some files couldn't be sent (${r.failedParts} part(s) failed); upload the folder again to retry` : '',
        ].filter(Boolean);
        store.update(chatKey, key, {
          status: 'ready',
          id: r.id,
          kind: 'folder',
          chars: r.chars,
          detail: `${r.read} files ready`,
          warning: problems.length ? problems.join('. ') + '.' : r.warning || undefined,
          info:
            `${r.read} files read.` +
            (r.skipped ? ` ${r.skipped} not needed for answers (build output, caches, .git, binaries, pictures); they are still listed in the folder tree.` : ''),
        });
        if (problems.length) {
          toast.warning(`${name}: ${problems.join('. ')}`, {
            duration: 15000,
            ...(diskFolders && r.unreadable
              ? { action: { label: 'Read it from this computer', onClick: () => void addDiskFolder() } }
              : {}),
          });
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : `Couldn't upload ${name}`;
        if (diskFolders) {
          // the browser couldn't open the files: let Jarvis read them from disk
          store.remove(chatKey, key);
          toast.error(`The browser couldn't open the files in ${name}.`, {
            description: 'Jarvis can read the folder straight from this computer instead.',
            duration: 20000,
            action: { label: 'Read it from this computer', onClick: () => void addDiskFolder() },
          });
        } else {
          store.update(chatKey, key, { status: 'error', error: msg, detail: msg });
          toast.error(msg, { duration: 10000 });
        }
      }
    },
    [chatKey, diskFolders, addDiskFolder],
  );

  const addFiles = useCallback(
    async (files: File[], paths?: string[]) => {
      let list = files.filter((f) => f.size > 0 || f.name);
      if (!list.length) return;
      // folders (picked or dropped) go up as one item each; loose files as before
      if (isFolderUpload(list, paths)) {
        const groups = new Map<string, FolderPick[]>();
        const loose: File[] = [];
        const loosePaths: string[] = [];
        list.forEach((f, i) => {
          const path = relPath(f, paths?.[i]);
          if (!path.includes('/')) {
            loose.push(f);
            loosePaths.push(path);
            return;
          }
          const top = path.split('/')[0];
          if (!groups.has(top)) groups.set(top, []);
          groups.get(top)!.push({ file: f, path });
        });
        for (const picks of groups.values()) void addFolder(picks);
        if (!loose.length) return;
        list = loose;
        paths = loosePaths;
      }
      const store = useAttachments.getState();
      const items: Attachment[] = list.map((f, i) => ({
        key: generateId(),
        name: paths?.[i] || (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name,
        status: 'uploading',
      }));
      store.add(chatKey, items);
      // upload in small batches so one huge file doesn't block the rest
      for (let start = 0; start < list.length; start += 8) {
        // big photos are shrunk first: much faster to send and to read
        const batch = await Promise.all(list.slice(start, start + 8).map(shrinkImage));
        const names = items.slice(start, start + 8);
        try {
          const done = await uploadChatFiles(batch, names.map((n) => n.name), useAppStore.getState().selectedModel, privateRef.current);
          done.forEach((r, i) => {
            const key = names[i].key;
            if (r.error || !r.id) {
              store.update(chatKey, key, { status: 'error', error: r.error || 'Upload failed' });
            } else {
              store.update(chatKey, key, {
                status: 'ready',
                id: r.id,
                kind: r.kind,
                chars: r.chars,
                warning: r.warning || undefined,
              });
              if (r.warning) toast.warning(`${r.name}: ${r.warning}`, { duration: 9000 });
            }
          });
        } catch (err) {
          const msg = err instanceof Error ? err.message : 'Upload failed';
          names.forEach((n) => store.update(chatKey, n.key, { status: 'error', error: msg }));
          toast.error(msg);
        }
      }
    },
    [chatKey, addFolder],
  );

  const removeAttachment = useCallback(
    (a: Attachment) => {
      useAttachments.getState().remove(chatKey, a.key);
      if (a.id) void deleteChatFile(a.id);
    },
    [chatKey],
  );
  const isCurrentChatStreaming = streamState.isStreaming && streamState.conversationId === activeId;

  const {
    state: speechState,
    error: speechError,
    available: speechAvailable,
    startRecording,
    stopRecording,
    recheck: recheckSpeech,
  } = useSpeech();

  // Abort in-flight stream when the user switches models mid-generation.
  // This prevents errors from trying to continue a stream with a stale model.
  const prevModelRef = useRef(selectedModel);
  useEffect(() => {
    if (prevModelRef.current !== selectedModel && streamState.isStreaming) {
      abortRef.current?.abort();
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      resetStream();
      abortRef.current = null;
    }
    prevModelRef.current = selectedModel;
  }, [selectedModel, streamState.isStreaming, resetStream]);

  const micDisabled = !speechEnabled || streamState.isStreaming;
  const micReason: 'not-enabled' | 'streaming' | undefined =
    !speechEnabled ? 'not-enabled'
    : streamState.isStreaming ? 'streaming'
    : undefined;

  useEffect(() => {
    if (speechError) {
      toast.error(speechError, { duration: 8000 });
    }
  }, [speechError]);

  const handleMicClick = useCallback(async () => {
    // On the live site the server always has a way to hear speech: record, and
    // if it really can't, its own message says why.
    if (!speechAvailable && !onCloud && !(await recheckSpeech())) {
      toast.error("This computer isn't set up to hear speech yet. Add a Gemini key under Cloud Models, or install Whisper.");
      return;
    }
    if (speechState === 'recording') {
      try {
        const { text, language } = await stopRecording();
        if (text) {
          if (useAppStore.getState().settings.voiceAutoSend) {
            // speak and it's sent: Jarvis answers out loud
            const typedSoFar = input.trim();
            sendRef.current(typedSoFar ? `${typedSoFar} ${text}` : text, language);
          } else {
            voiceInputRef.current = true;
            voiceLangRef.current = language;
            setInput((prev) => (prev ? prev + ' ' + text : text));
            // Focus the box so the transcript can be corrected, then Enter.
            requestAnimationFrame(() => textareaRef.current?.focus());
          }
        } else {
          toast('Nothing was heard. Try again a little closer to the mic.');
        }
      } catch {
        // Error is captured in useSpeech
      }
    } else {
      // A new voice request interrupts whatever is being spoken.
      useTtsStore.getState().stop();
      await startRecording();
    }
  }, [speechState, startRecording, stopRecording, input, speechAvailable, recheckSpeech, onCloud]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 200) + 'px';
  }, [input]);

  const stopStreaming = useCallback(() => {
    abortRef.current?.abort();
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    resetStream();
  }, [resetStream]);

  const sendMessage = useCallback(async (spokenText?: string, spokenLang?: string) => {
    const content = (typeof spokenText === 'string' ? spokenText : input).trim();
    if (!content || streamState.isStreaming) return;
    if (attachments.some((a) => a.status === 'uploading')) {
      toast('Wait a moment: your files are still being read.');
      return;
    }
    if (!selectedModel) {
      toast.error('Pick a model first (⌘K)');
      return;
    }

    setInput('');

    // Decide now, from how the question was entered, whether the reply is
    // spoken. Typed questions are never spoken unless the user chose
    // "always" in Settings; the Speak button on each reply still works.
    // "speak the answer you gave": play the last answer now, no new question
    if (asksToReplayLast(content) && useAppStore.getState().settings.voiceOutputEnabled) {
      const msgs = useAppStore.getState().messages;
      const last = [...msgs].reverse().find((m) => m.role === 'assistant' && m.content.trim());
      if (last) {
        setInput('');
        void useTtsStore.getState().speak(last.id, last.content, detectTextLang(last.content));
        return;
      }
    }
    const viaVoice = typeof spokenText === 'string' || voiceInputRef.current;
    voiceInputRef.current = false;
    const voiceSettings = useAppStore.getState().settings;
    // A typed "speak" / "read it aloud" / "பேசு" also gets a spoken answer
    const askedToSpeak = !viaVoice && voiceSettings.voiceOutputEnabled && asksToSpeak(content);
    const speakReply = shouldSpeakReply(voiceSettings, viaVoice) || askedToSpeak;
    const replyLang =
      requestedLang(content) ||
      (typeof spokenText === 'string' ? spokenLang : voiceLangRef.current) ||
      detectTextLang(content);
    voiceLangRef.current = '';
    // Any new question stops the previous answer's speech.
    useTtsStore.getState().stop();

    let convId = activeId;
    if (!convId) {
      convId = createConversation(selectedModel);
      useAttachments.getState().move(NEW_CHAT, convId);
    }
    const chatFiles = (useAttachments.getState().byChat[convId] || []).filter(
      (a) => a.status === 'ready' && a.id,
    );
    const newlyAttached = chatFiles.filter((a) => !a.announced);
    newlyAttached.forEach((a) => useAttachments.getState().update(convId!, a.key, { announced: true }));

    const userMsg: ChatMessage = {
      id: generateId(),
      role: 'user',
      content,
      timestamp: Date.now(),
      inputMode: viaVoice ? 'voice' : 'text',
      ...(newlyAttached.length
        ? { attachments: newlyAttached.map((a) => ({ name: a.name, kind: a.kind })) }
        : {}),
    };
    addMessage(convId, userMsg);

    // Build API messages before adding assistant placeholder
    const currentMessages = useAppStore.getState().messages;
    const apiMessages = currentMessages.map((m) => ({
      role: m.role as string,
      // answers about private files stay on this computer
      content: m.private && !privateFiles ? '(about a private file; not shared here)' : m.content,
    }));
    // "what did I ask first?" is answered from the chats, not from the web
    const aboutPast = asksAboutPast(content);
    let direct = aboutPast || onCloud || (fast && !needsTools(content));
    // Things that change (prices, news, who holds an office) are looked up on
    // the web. On the owner's own computer the tools agent does this already.
    const autoWeb =
      !deepResearch &&
      !viaVoice &&
      !aboutPast &&
      // (with files in the chat, "this", "it" or "the PDF" may mean them)
      (chatFiles.length === 0 ||
        (!newlyAttached.length && !/\b(files?|pdfs?|docs?|documents?|sheets?|slides?|images?|pictures?|folders?|this|these|that|it|they|them)\b/i.test(content))) &&
      (!isOwner || !!useAuth.getState().config?.cloud) &&
      needsFreshFacts(content);
    let onWeb = (deepResearch && !aboutPast) || autoWeb;
    let sendPrivate = false;
    let answeredBy = '';

    const assistantMsg: ChatMessage = {
      id: generateId(),
      role: 'assistant',
      content: '',
      timestamp: Date.now(),
      isResearch: onWeb || undefined,
    };
    addMessage(convId, assistantMsg);
    if (speakReply) {
      const tts = useTtsStore.getState();
      void tts.ensureHealth();
      tts.beginStream(assistantMsg.id, replyLang);
    }

    // Start streaming
    const startTime = Date.now();
    const timer = setInterval(() => {
      setStreamState({ elapsedMs: Date.now() - startTime });
    }, 100);
    timerRef.current = timer;

    const controller = new AbortController();
    abortRef.current = controller;

    let accumulatedContent = '';
    let usage: TokenUsage | undefined;
    let complexity: { score: number; tier: string; suggested_max_tokens: number } | undefined;
    let audioMeta: { url: string } | undefined;
    let routedEngine: string | undefined;
    const toolCalls: ToolCallInfo[] = [];
    const researchTraces: ResearchSearchTrace[] = [];
    const researchSourcesByRef = new Map<number, ResearchSource>();
    const flushSources = () =>
      Array.from(researchSourcesByRef.values()).sort((a, b) => a.ref - b.ref);
    let lastFlush = 0;
    // saving a very long chat takes a moment: do it less often then
    let flushEvery = 80;
    const pace = (began: number) => Math.min(1500, Math.max(80, (Date.now() - began) * 8));
    let ttftMs: number | undefined;
    let streamFailed = false;

    setStreamState({
      conversationId: convId,
      isStreaming: true,
      phase: onWeb ? 'Researching...' : 'Generating...',
      elapsedMs: 0,
      activeToolCalls: [],
      content: '',
    });
    useAppStore.getState().addLogEntry({
      timestamp: Date.now(),
      level: 'info',
      category: 'chat',
      message: deepResearch
        ? `Research: "${content.slice(0, 80)}${content.length > 80 ? '...' : ''}"`
        : `Request: "${content.slice(0, 80)}${content.length > 80 ? '...' : ''}" → ${selectedModel}`,
    });

    try {
      if (onWeb) try {
        for await (const ev of streamResearch(
          content,
          selectedModel,
          controller.signal,
          // the last messages before this one, so follow-up questions work
          apiMessages
            .slice(0, -1)
            .slice(-8)
            .map((m) => ({ role: m.role, content: m.content.slice(0, 1500) })),
          autoWeb,
        )) {
          if (ev.type === 'search_call') {
            const trace: ResearchSearchTrace = {
              id: generateId(),
              query: ev.arguments?.query ?? '',
              person: ev.arguments?.person,
              timeRange: ev.arguments?.time_range,
              status: 'pending',
            };
            researchTraces.push(trace);
            setStreamState({ phase: `Searching: ${trace.query}` });
            updateLastAssistant(
              convId,
              accumulatedContent,
              undefined,
              undefined,
              undefined,
              undefined,
              [...researchTraces],
              flushSources(),
            );
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(),
              level: 'info',
              category: 'tool',
              message: `Search: "${trace.query}"${trace.person ? ` (person: ${trace.person})` : ''}`,
            });
          } else if (ev.type === 'search_result') {
            const waiting = [...researchTraces].reverse().filter((t) => t.status === 'pending');
            const pending = waiting.find((t) => t.query === ev.query) ?? waiting[0];
            if (pending) {
              pending.status = 'complete';
              pending.numHits = ev.num_hits;
              pending.topTitles = ev.top_titles;
            }
            if (ev.sources) {
              for (const src of ev.sources) {
                if (src && typeof src.ref === 'number' && !researchSourcesByRef.has(src.ref)) {
                  researchSourcesByRef.set(src.ref, src);
                }
              }
            }
            updateLastAssistant(
              convId,
              accumulatedContent,
              undefined,
              undefined,
              undefined,
              undefined,
              [...researchTraces],
              flushSources(),
            );
          } else if (ev.type === 'reading') {
            researchTraces.push({
              id: generateId(),
              query: '',
              status: 'pending',
              numHits: ev.pages,
              sites: ev.sites,
            });
            setStreamState({ phase: `Reading ${ev.pages} pages` });
            updateLastAssistant(
              convId, accumulatedContent, undefined, undefined, undefined, undefined,
              [...researchTraces], flushSources(),
            );
          } else if (ev.type === 'sources') {
            for (const t of researchTraces) if (t.sites) t.status = 'complete';
            for (const src of ev.sources) researchSourcesByRef.set(src.ref, src);
            updateLastAssistant(
              convId, accumulatedContent, undefined, undefined, undefined, undefined,
              [...researchTraces], flushSources(),
            );
          } else if (ev.type === 'final_text') {
            accumulatedContent = ev.text;
            setStreamState({ content: accumulatedContent, phase: '' });
          } else if (ev.type === 'synthesis') {
            if (!ttftMs) ttftMs = Date.now() - startTime;
            accumulatedContent += ev.text;
            setStreamState({ content: accumulatedContent, phase: '' });
            const now = Date.now();
            if (now - lastFlush >= flushEvery) {
              updateLastAssistant(
                convId,
                accumulatedContent,
                undefined,
                undefined,
                undefined,
                undefined,
                [...researchTraces],
                flushSources(),
              );
              flushEvery = pace(now);
              lastFlush = Date.now();
            }
          } else if (ev.type === 'system_metrics') {
            // Live GPU sample — feed straight to the System panel so Power
            // (W) and Energy (kJ) tick up in real time as the agent runs.
            useAppStore.getState().setLiveEnergy({
              power_w: ev.power_w,
              energy_j: ev.energy_j,
              duration_s: ev.duration_s,
            });
          } else if (ev.type === 'error') {
            if (autoWeb && !accumulatedContent) throw new Error(ev.message);
            // Backend setup/worker failure (Ollama down, planner model
            // missing, KnowledgeStore locked, etc.). Without surfacing the
            // message, the user sees only the generic "No response was
            // generated" fallback and has no way to self-diagnose.
            const msg = ev.message || 'Research failed (no detail provided)';
            accumulatedContent = accumulatedContent
              ? `${accumulatedContent}\n\n**Research stopped:** ${msg}`
              : `**Research failed:** ${msg}`;
            setStreamState({ content: accumulatedContent, phase: '' });
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(),
              level: 'error',
              category: 'chat',
              message: `Deep Research error: ${msg}`,
            });
            toast.error(msg, { duration: 8000 });
          } else if (ev.type === 'done') {
            if (ev.sources) {
              // only the websites the answer really rests on
              researchSourcesByRef.clear();
              for (const src of ev.sources) researchSourcesByRef.set(src.ref, src);
              if (!ev.sources.length) {
                updateLastAssistant(convId, accumulatedContent, undefined, undefined, undefined, undefined, undefined, []);
              }
            }
            if (ev.usage) {
              usage = {
                prompt_tokens: ev.usage.prompt_tokens ?? 0,
                completion_tokens: ev.usage.completion_tokens ?? 0,
                total_tokens:
                  ev.usage.total_tokens ??
                  (ev.usage.prompt_tokens ?? 0) +
                    (ev.usage.completion_tokens ?? 0),
              };
              // Optimistically roll this research turn into the session
              // counters so the Session panel updates the moment the
              // stream finishes, regardless of how /v1/savings aggregates
              // research telemetry server-side.
              useAppStore.getState().incrementSavings(usage);
            }
            // Hold the final live numbers visible for a beat so the panel
            // doesn't flash to 0 between the SSE close and the next
            // /v1/telemetry/energy poll picking up the persisted record.
            window.setTimeout(() => {
              useAppStore.getState().setLiveEnergy(null);
            }, 1500);
            break;
          }
        }
      } catch (err: any) {
        // looked up by itself and it didn't work (daily limit…): just answer
        if (!autoWeb || accumulatedContent || err?.name === 'AbortError') throw err;
        onWeb = false;
        researchTraces.length = 0;
        setStreamState({ phase: 'Generating...' });
      }
      if (!onWeb) {
        // Attached files: send the parts that answer this question (all of a
        // small file) as the model's instructions, and answer directly. This
        // runs after the reply bubble appears, so the normal typing indicator
        // is all the user sees (no pop-up).
        let fileAnswer = '';
        // "draw a cat", "make a logo for…", or "make it blue" right after a
        // picture: make the picture instead of a text answer
        const previousPicture = lastPicture(currentMessages.slice(0, -1));
        if (
          !newlyAttached.length &&
          !aboutPast &&
          (await asksForPicture(content, !!previousPicture))
        ) {
          setStreamState({ phase: 'Creating your picture…' });
          try {
            const pic = await makePictures(content, previousPicture, controller.signal);
            if (pic.status !== 'not_image') {
              fileAnswer = pictureReply(pic);
              routedEngine = 'cloud';
              answeredBy = 'picture';
              if (pic.engine) {
                answeredBy = pic.engine;
                routedEngine = pic.engine.startsWith('NVIDIA') ? 'nim' : 'cloud';
              }
            }
          } catch (err) {
            if (controller.signal.aborted) throw err;
            toast.error(err instanceof Error ? err.message : "Couldn't make the picture");
          }
        }
        if (!fileAnswer && chatFiles.length) {
          try {
            const ctx = await fetchFileContext(
              chatFiles.map((a) => a.id!),
              content,
              {
                force: newlyAttached.length > 0,
                newIds: newlyAttached.map((a) => a.id!).filter(Boolean),
                // the laptop model reads long text slowly: send less of it
                budgetChars: privateFiles ? 8000 : 14000,
                followup: !!usedFilesRef.current[convId]?.length,
                lastIds: usedFilesRef.current[convId] || [],
                model: selectedModel,
                private: privateFiles,
              },
            );
            if (controller.signal.aborted) throw new DOMException('Stopped', 'AbortError');
            const before = usedFilesRef.current[convId] || [];
            const now = ctx.system || ctx.answer ? ctx.used_ids || [] : [];
            // different files than the last answer: earlier replies were about
            // something else, so they are not sent along (no mixing up)
            const sameFiles = now.length === before.length && now.every((id) => before.includes(id));
            usedFilesRef.current[convId] = now;
            if (privateFiles && now.length) useAppStore.getState().markPrivate(convId);
            try {
              sessionStorage.setItem('openjarvis-last-files', JSON.stringify(usedFilesRef.current));
            } catch { /* storage unavailable */ }
            if (ctx.answer) {
              // Only pictures were asked about and the vision model already
              // answered: show that answer (no second model to load).
              fileAnswer = ctx.answer;
              // label the reply with the engine that really answered
              routedEngine = ctx.answered_by?.startsWith('gemini-')
                ? 'cloud'
                : ctx.answered_by?.includes('/')
                  ? 'nim'
                  : routedEngine;
              answeredBy = ctx.answered_by || '';
            } else if (ctx.system) {
              // A small local model follows file text best with only a little
              // recent history around it. Cloud models get the whole chat, so
              // Jarvis still knows what was said before the file.
              const small = privateFiles || /^[^/]+:/.test(selectedModel);
              const earlier = apiMessages.slice(0, -1);
              const recent = small ? (sameFiles ? earlier.slice(-4) : []) : earlier;
              const question = apiMessages[apiMessages.length - 1];
              apiMessages.length = 0;
              apiMessages.push(
                ...recent,
                {
                  role: 'user',
                  content: `${ctx.system}\n\n===== END OF FILES =====\n\nMy question about these files: ${question.content}`,
                },
              );
              direct = true;
              sendPrivate = privateFiles;
            }
          } catch (err) {
            if (controller.signal.aborted) throw err;
            toast.error(err instanceof Error ? err.message : "Couldn't read the attached files");
          }
        }
        if (fileAnswer) {
          accumulatedContent = fileAnswer;
          ttftMs = Date.now() - startTime;
          setStreamState({ content: accumulatedContent, phase: '' });
        } else
      for await (const sseEvent of streamChat(
        { model: selectedModel, messages: apiMessages, conversation_id: convId, use_memory: usesMemory(), stream: true, temperature, max_tokens: maxTokens, direct, private: sendPrivate, ...(speakReply ? { voice: replyLang } : {}) },
        controller.signal,
      )) {
        const eventName = sseEvent.event;

        if (eventName === 'agent_turn_start') {
          setStreamState({ phase: 'Agent thinking...' });
        } else if (eventName === 'inference_start') {
          setStreamState({ phase: 'Generating...' });
          useAppStore.getState().addLogEntry({
            timestamp: Date.now(), level: 'info', category: 'chat',
            message: `Generating with ${selectedModel}...`,
          });
        } else if (eventName === 'tool_call_start') {
          try {
            const data = JSON.parse(sseEvent.data);
            const tc: ToolCallInfo = {
              id: generateId(),
              tool: data.tool,
              arguments: serializeToolCallArguments(data.arguments),
              status: 'running',
            };
            toolCalls.push(tc);
            setStreamState({
              phase: `Calling ${data.tool}...`,
              activeToolCalls: [...toolCalls],
            });
            updateLastAssistant(convId, accumulatedContent, [...toolCalls]);
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(), level: 'info', category: 'tool',
              message: `Calling ${data.tool}(${serializeToolCallArguments(data.arguments)})`,
            });
          } catch {}
        } else if (eventName === 'tool_call_end') {
          try {
            const data = JSON.parse(sseEvent.data);
            const tc = toolCalls.find(
              (t) => t.tool === data.tool && t.status === 'running',
            );
            if (tc) {
              tc.status = data.success ? 'success' : 'error';
              tc.latency = data.latency;
              tc.result = data.result;
            }
            setStreamState({
              phase: 'Generating...',
              activeToolCalls: [...toolCalls],
            });
            updateLastAssistant(convId, accumulatedContent, [...toolCalls]);
          } catch {}
        } else {
          try {
            const data = JSON.parse(sseEvent.data);
            const delta = data.choices?.[0]?.delta;
            if (data.usage) usage = data.usage;
            if (data.complexity) complexity = data.complexity;
            audioMeta = audioFromCompletionChunk(data) ?? audioMeta;
            routedEngine = engineFromCompletionChunk(data) ?? routedEngine;
            if (typeof data.telemetry?.model === 'string') answeredBy = data.telemetry.model;
            if (delta?.content) {
              if (!ttftMs) ttftMs = Date.now() - startTime;
              accumulatedContent += delta.content;
              setStreamState({ content: accumulatedContent, phase: '' });
              // Start speaking finished sentences while the rest streams in.
              if (speakReply) useTtsStore.getState().feedStream(assistantMsg.id, accumulatedContent);

              const now = Date.now();
              if (now - lastFlush >= flushEvery) {
                updateLastAssistant(
                  convId,
                  accumulatedContent,
                  toolCalls.length > 0 ? [...toolCalls] : undefined,
                );
                flushEvery = pace(now);
                lastFlush = Date.now();
              }
            }
            if (data.choices?.[0]?.finish_reason === 'stop') break;
          } catch {}
        }
      }
      }
    } catch (err: any) {
      // Never speak an interrupted or failed reply.
      if (speakReply) {
        streamFailed = true;
        useTtsStore.getState().stop();
      }
      if (err.name === 'AbortError') {
        // User cancelled or model switch — keep whatever was accumulated
        if (!accumulatedContent) accumulatedContent = '(Generation stopped)';
      } else {
        const errMsg = err?.message || String(err);
        accumulatedContent =
          accumulatedContent || `Error: ${errMsg}`;
        useAppStore.getState().addLogEntry({
          timestamp: Date.now(), level: 'error', category: 'chat',
          message: `Stream error: ${errMsg}`,
        });
      }
      // If we tore out mid-research, make sure the live System panel
      // numbers don't get stuck on the last sample.
      useAppStore.getState().setLiveEnergy(null);
    } finally {
      if (!accumulatedContent) {
        accumulatedContent = 'No response was generated. Please try again.';
        streamFailed = true;
        if (speakReply) useTtsStore.getState().stop();
      }
      const totalMs = Date.now() - startTime;
      const appState = useAppStore.getState();
      const selectedOwner = appState.models.find((m) => m.id === selectedModel)?.owned_by;
      const engineLabel = resolveChatEngine({
        routedEngine,
        serverEngine: appState.serverInfo?.engine,
        selectedModel,
        selectedOwner,
      });
      const telemetry: MessageTelemetry = {
        engine: engineLabel,
        model_id: answeredBy || selectedModel,
        total_ms: totalMs,
        ttft_ms: ttftMs,
        tokens_per_sec: usage?.completion_tokens
          ? usage.completion_tokens / (totalMs / 1000)
          : undefined,
        complexity_score: complexity?.score,
        complexity_tier: complexity?.tier,
        suggested_max_tokens: complexity?.suggested_max_tokens,
      };
      // audioMeta comes from the completion itself, above: the server sets it
      // only when this run produced audio.

      if (speakReply && !streamFailed) {
        useTtsStore.getState().endStream(assistantMsg.id, accumulatedContent);
      }

      updateLastAssistant(
        convId,
        accumulatedContent,
        toolCalls.length > 0 ? toolCalls : undefined,
        usage,
        telemetry,
        audioMeta,
        researchTraces.length > 0 ? researchTraces : undefined,
        researchSourcesByRef.size > 0 ? flushSources() : undefined,
      );
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      resetStream();
      useAppStore.getState().addLogEntry({
        timestamp: Date.now(), level: 'info', category: 'chat',
        message: `Response: ${accumulatedContent.length} chars`,
      });
      abortRef.current = null;

      // Research path updates session counters optimistically from the
      // `done` event's usage payload — re-fetching here would overwrite
      // it with a potentially stale snapshot if the server's research
      // telemetry hasn't been merged into /v1/savings yet.
      if (!deepResearch && isOwner) {
        fetchSavings()
          .then((data) => useAppStore.getState().setSavings(data))
          .catch(() => {});
      }
    }
  }, [
    input,
    activeId,
    selectedModel,
    streamState.isStreaming,
    createConversation,
    addMessage,
    updateLastAssistant,
    setStreamState,
    resetStream,
    deepResearch,
    temperature,
    maxTokens,
    attachments,
    fast,
  ]);
  sendRef.current = (text?: string, lang?: string) => void sendMessage(text, lang);

  // Escape stops speech from anywhere on the page.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && useTtsStore.getState().state !== 'idle') {
        useTtsStore.getState().stop();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  };

  return (
    <div className={`composer-dock${hasMessages ? ' has-fade' : ''}`}>
    <div className="px-4 pb-3 pt-4" style={{ maxWidth: 'var(--chat-max-width)', margin: '0 auto', width: '100%' }}>
      <input
        ref={fileInputRef}
        type="file"
        multiple
        hidden
        onChange={(e) => {
          void addFiles(Array.from(e.target.files || []));
          e.target.value = '';
        }}
      />
      <input
        ref={folderInputRef}
        type="file"
        multiple
        hidden
        {...({ webkitdirectory: '', directory: '' } as Record<string, string>)}
        onChange={(e) => {
          void addFiles(Array.from(e.target.files || []));
          e.target.value = '';
        }}
      />
      <div
        className={`composer${dragging ? ' is-dragging' : ''}`}
        onDragOver={(e) => {
          if (e.dataTransfer.types.includes('Files')) {
            e.preventDefault();
            setDragging(true);
          }
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={async (e) => {
          if (!e.dataTransfer.types.includes('Files')) return;
          e.preventDefault();
          setDragging(false);
          const dropped = await filesFromDrop(e.dataTransfer.items);
          if (dropped.files.length) void addFiles(dropped.files, dropped.paths);
          else void addFiles(Array.from(e.dataTransfer.files));
        }}
      >
      {attachments.length > 0 && (
        <div className="flex flex-wrap gap-1.5 px-3 pt-3" aria-label="Attached files">
          {attachments.map((a) => (
            <span
              key={a.key}
              className={`inline-flex items-center gap-1.5 px-2 py-1 rounded-lg text-xs ${a.kind === 'folder' ? 'max-w-[420px]' : 'max-w-[260px]'}`}
              style={{
                background: 'var(--color-bg-secondary)',
                border: `1px solid ${a.status === 'error' ? 'var(--color-error)' : a.warning ? 'var(--color-warning, #d97706)' : 'var(--color-border)'}`,
                color: 'var(--color-text-secondary)',
              }}
              title={
                a.error ||
                [a.warning, a.info].filter(Boolean).join(' ') ||
                (a.status === 'ready'
                  ? `${a.name}: ${a.kind}, ${(a.chars ?? 0).toLocaleString()} characters read`
                  : `Reading ${a.name}…`)
              }
            >
              {a.status === 'uploading' ? (
                <Loader2 size={12} className="animate-spin shrink-0" />
              ) : a.status === 'error' || a.warning ? (
                <AlertTriangle size={12} className="shrink-0" style={{ color: a.status === 'error' ? 'var(--color-error)' : '#d97706' }} />
              ) : a.kind === 'folder' ? (
                <Folder size={12} className="shrink-0" />
              ) : (
                <FileText size={12} className="shrink-0" />
              )}
              {a.id ? (
                <a
                  href={`${getBase()}/v1/chat-files/${a.id}/text`}
                  target="_blank"
                  rel="noreferrer"
                  className={`truncate hover:underline ${a.kind === 'folder' ? 'shrink-0 max-w-[200px] font-medium' : ''}`}
                  title="See exactly what was read from this file"
                >
                  {a.name}
                </a>
              ) : (
                <span className={`truncate ${a.kind === 'folder' ? 'shrink-0 max-w-[200px] font-medium' : ''}`}>{a.name}</span>
              )}
              {a.kind === 'folder' && a.detail && (
                <span className="truncate" style={{ color: 'var(--color-text-tertiary)' }}>
                  {a.detail}
                </span>
              )}
              <button
                type="button"
                onClick={() => removeAttachment(a)}
                className="shrink-0 opacity-60 hover:opacity-100 cursor-pointer"
                aria-label={`Remove ${a.name}`}
                title="Remove"
              >
                <X size={12} />
              </button>
            </span>
          ))}
        </div>
      )}
        <textarea
          ref={textareaRef}
          value={input}
          onChange={(e) => {
            if (!e.target.value.trim()) voiceInputRef.current = false;
            setInput(e.target.value);
          }}
          onKeyDown={handleKeyDown}
          onPaste={(e) => {
            const pasted = Array.from(e.clipboardData.files || []);
            if (pasted.length) {
              e.preventDefault();
              void addFiles(
                pasted.map((f, i) =>
                  f.name && f.name !== 'image.png'
                    ? f
                    : new File([f], `pasted-image-${Date.now()}-${i + 1}.png`, { type: f.type }),
                ),
              );
            }
          }}
          placeholder={
            !selectedModel
              ? 'Pick a model first (Ctrl+K)'
              : attachments.length
                ? 'Ask anything about your files'
                : 'Message Jarvis'
          }
          rows={1}
          className="w-full bg-transparent outline-none resize-none text-[15px] leading-relaxed px-4 pt-3.5 pb-1"
          style={{ color: 'var(--color-text)', maxHeight: '240px' }}
          aria-label="Message Jarvis"
          disabled={streamState.isStreaming || modelLoading}
        />
        <div className="flex items-center gap-1 px-2 pb-2 pt-1">
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={streamState.isStreaming}
            className="icon-btn shrink-0"
            title="Attach files: PDF, Word, PowerPoint, Excel, photos, text, code, zip…"
            aria-label="Attach files"
          >
            <Paperclip size={17} />
          </button>
          <button
            type="button"
            onClick={() => (diskFolders ? void addDiskFolder() : folderInputRef.current?.click())}
            disabled={streamState.isStreaming}
            className="icon-btn shrink-0"
            title={diskFolders ? 'Attach a folder from this computer' : 'Attach a whole folder'}
            aria-label="Attach a folder"
          >
            <FolderUp size={17} />
          </button>
          <span className="w-px h-5 mx-1 shrink-0" style={{ background: 'var(--color-border)' }} aria-hidden="true" />
          <div className="flex items-center gap-1 min-w-0 overflow-x-auto">
            <button
              type="button"
              onClick={() => setDeepResearch(!deepResearch)}
              disabled={streamState.isStreaming}
              aria-pressed={deepResearch}
              className="chip-toggle shrink-0"
              title={deepResearch ? 'Deep Research: on' : 'Deep Research: off'}
            >
              <Search size={13} />
              Deep Research
            </button>
            {/* (on the live site every answer takes the fast way) */}
            {!onCloud && <button
              type="button"
              onClick={toggleFast}
              aria-pressed={fast}
              className="chip-toggle shrink-0"
              title={
                fast
                  ? 'Fast answers: on. Plain questions skip the tool agent; questions that need tools (web, code) still use it.'
                  : 'Fast answers: off. Every question goes through the tool agent (slower).'
              }
            >
              <Zap size={13} />
              Fast
            </button>}
            {!onCloud && <button
              type="button"
              onClick={togglePrivate}
              aria-pressed={privateFiles}
              data-testid="private-toggle"
              className="chip-toggle shrink-0"
              title={
                privateFiles
                  ? 'Private: on. Attached files and pictures are read only by the models on this computer (slower).'
                  : 'Private: off. Fast cloud models (Gemini, NVIDIA) may read attached files and pictures.'
              }
            >
              <Lock size={13} />
              Private
            </button>}
          </div>
          <div className="flex-1" />
          {ttsState !== 'idle' && (
            <button
              type="button"
              onClick={stopSpeaking}
              className="chip-toggle shrink-0" aria-pressed="true"
              title="Stop speaking (Esc)"
              aria-label="Stop speaking"
            >
              <Square size={12} />
              {ttsState === 'loading' ? 'Preparing voice…' : 'Stop speaking'}
            </button>
          )}
          {isCurrentChatStreaming ? (
            <button
              onClick={stopStreaming}
              className="send-btn shrink-0"
              title="Stop generating"
              aria-label="Stop generating"
            >
              <Square size={14} fill="currentColor" />
            </button>
          ) : (
            <div className="flex items-center gap-1 shrink-0">
              {!micDisabled && <VoiceLanguagePicker />}
              <MicButton
                state={speechState}
                onClick={handleMicClick}
                disabled={micDisabled}
                reason={micReason}
              />
              <button
                onClick={() => void sendMessage()}
                disabled={streamState.isStreaming || !input.trim() || modelLoading || !selectedModel}
                title={selectedModel ? 'Send message (Enter)' : 'Pick a model first (Ctrl+K)'}
                aria-label="Send message"
                className="send-btn"
              >
                <ArrowUp size={18} strokeWidth={2.25} />
              </button>
            </div>
          )}
        </div>
      </div>
      {deepResearch && corpusSync.syncing && corpusSync.itemsSynced > 0 && (
          <div
            className="text-[11px] leading-snug mt-2 px-2"
            style={{ color: 'var(--color-text-tertiary)' }}
          >
            Searching over{' '}
            <span key={corpusSync.itemsSynced} className="sync-bump" style={{ color: 'var(--color-text-secondary)' }}>
              {corpusSync.itemsSynced.toLocaleString()}
            </span>{' '}
            items — sync in progress, results will improve as more data is indexed.
          </div>
        )}
      <p className="mt-2 text-center text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
        Jarvis can make mistakes. Check important facts. Shift+Enter for a new line.
      </p>
    </div>
    </div>
  );
}
