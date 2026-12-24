import { useState } from 'react';
import { Volume2 } from 'lucide-react';
import { checkVoices, type VoiceCheck as Result } from '../../lib/api';
import { useAppStore } from '../../lib/store';
import { useTtsStore } from '../../lib/tts';
import { VOICE_LANGS } from '../../lib/voiceLang';

const SAMPLES: Record<string, string> = {
  en: "Hello! I'm Jarvis. How can I help you today?",
  ta: 'வணக்கம்! நான் ஜார்விஸ். இன்று உங்களுக்கு எப்படி உதவலாம்?',
  hi: 'नमस्ते! मैं जार्विस हूँ। आज मैं आपकी क्या मदद कर सकता हूँ?',
  ml: 'നമസ്കാരം! ഞാൻ ജാർവിസ് ആണ്. ഇന്ന് ഞാൻ എങ്ങനെ സഹായിക്കണം?',
  te: 'నమస్కారం! నేను జార్విస్. ఈరోజు మీకు ఎలా సహాయం చేయగలను?',
  kn: 'ನಮಸ್ಕಾರ! ನಾನು ಜಾರ್ವಿಸ್. ಇಂದು ನಿಮಗೆ ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?',
  bn: 'নমস্কার! আমি জার্ভিস। আজ আপনাকে কীভাবে সাহায্য করতে পারি?',
  mr: 'नमस्कार! मी जार्विस आहे. आज मी तुमची कशी मदत करू?',
  gu: 'નમસ્તે! હું જાર્વિસ છું. આજે હું તમારી કેવી રીતે મદદ કરી શકું?',
};

const ENGINE_NAMES: Record<string, string> = {
  edge: 'Microsoft neural voice',
  gtts: 'Google voice',
  local: 'Offline voice',
};

/** Check every language's voice on this computer, and play a sample of each. */
export function VoiceCheck() {
  const gender = useAppStore((s) => s.settings.voiceGender);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState('');

  const run = async () => {
    setBusy(true);
    setError('');
    try {
      setResult(await checkVoices(gender));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Voice check failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="voice-check">
      <button type="button" className="voice-check-run" onClick={run} disabled={busy}>
        {busy ? 'Checking voices…' : 'Check all voices'}
      </button>
      {error && <p className="voice-check-error">{error}</p>}
      <ul className="voice-check-list">
        {VOICE_LANGS.map((l) => {
          const r = result?.languages[l.code];
          const engine = r?.engine?.replace('+cache', '') || '';
          return (
            <li key={l.code}>
              <span className="voice-check-name">
                {l.native}
                {l.native !== l.name && <small>{l.name}</small>}
              </span>
              <span className={`voice-check-status${r ? (r.ok ? ' is-ok' : ' is-bad') : ''}`}>
                {!r ? '' : r.ok ? `${ENGINE_NAMES[engine] || engine}${r.ms ? `, ${(r.ms / 1000).toFixed(1)} s` : ''}` : 'Not available'}
              </span>
              <button
                type="button"
                className="voice-check-play"
                aria-label={`Hear Jarvis in ${l.name}`}
                title={`Hear Jarvis in ${l.name}`}
                onClick={() => void useTtsStore.getState().speak(`voice-sample-${l.code}`, SAMPLES[l.code], l.code)}
              >
                <Volume2 size={15} />
              </button>
            </li>
          );
        })}
      </ul>
      {result && !result.engines.edge && !result.engines.gtts && (
        <p className="voice-check-error">
          The multilingual voices aren&rsquo;t installed. Run <code>uv pip install edge-tts gTTS</code> in the Jarvis
          folder, then restart Jarvis.
        </p>
      )}
    </div>
  );
}
