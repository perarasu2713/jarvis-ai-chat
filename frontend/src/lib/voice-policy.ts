/** Decides whether an assistant reply is spoken automatically. */

export interface VoicePolicySettings {
  voiceOutputEnabled: boolean;
  voiceReplyMode: 'voice' | 'always' | 'never';
}

/**
 * Typed question  -> text only (unless the user chose "always").
 * Voice question  -> text + speech (default mode "voice").
 * Voice output off -> never speaks (global mute).
 * The per-message Speak button is separate and always works.
 */
export function shouldSpeakReply(settings: VoicePolicySettings, askedByVoice: boolean): boolean {
  if (!settings.voiceOutputEnabled) return false;
  if (settings.voiceReplyMode === 'always') return true;
  if (settings.voiceReplyMode === 'voice') return askedByVoice;
  return false;
}
