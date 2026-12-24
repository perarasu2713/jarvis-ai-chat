import { useEffect, useRef, useState } from 'react';
import { Check, Languages } from 'lucide-react';
import { useAppStore } from '../../lib/store';
import { VOICE_LANGS, langByCode } from '../../lib/voiceLang';

/** Which language you'll speak in: Auto (Jarvis detects it) or a fixed one. */
export function VoiceLanguagePicker() {
  const lang = useAppStore((s) => s.settings.voiceLanguage);
  const update = useAppStore((s) => s.updateSettings);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [open]);

  const current = lang === 'auto' ? null : langByCode(lang);
  const choose = (code: string) => {
    update({ voiceLanguage: code });
    setOpen(false);
  };

  return (
    <div className="voice-lang" ref={ref}>
      <button
        type="button"
        className="voice-lang-btn"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`Speaking language: ${current ? current.name : 'Auto-detect'}`}
        title="The language you'll speak in"
      >
        <Languages size={14} />
        <span>{current ? current.native : 'Auto'}</span>
      </button>
      {open && (
        <div className="voice-lang-menu" role="listbox" aria-label="Speaking language">
          <p className="voice-lang-head">I&rsquo;ll speak in</p>
          <button
            type="button"
            role="option"
            aria-selected={lang === 'auto'}
            className="voice-lang-item"
            onClick={() => choose('auto')}
          >
            <span>
              Auto-detect
              <small>Jarvis works out the language</small>
            </span>
            {lang === 'auto' && <Check size={14} />}
          </button>
          {VOICE_LANGS.map((l) => (
            <button
              key={l.code}
              type="button"
              role="option"
              aria-selected={lang === l.code}
              className="voice-lang-item"
              onClick={() => choose(l.code)}
            >
              <span>
                {l.native}
                {l.native !== l.name && <small>{l.name}</small>}
              </span>
              {lang === l.code && <Check size={14} />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
