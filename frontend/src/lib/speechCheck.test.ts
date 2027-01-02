import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { micProblem, recordingName, transcribeWithRetry, watchSpeech } from './speechCheck';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe('the microphone button', () => {
  it('a failed check (restart, weak connection) never switches it off', async () => {
    const told: boolean[] = [];
    const check = vi.fn().mockRejectedValueOnce(new Error('502')).mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ available: true });
    const stop = watchSpeech(check, (a) => told.push(a));
    await vi.advanceTimersByTimeAsync(10000);
    expect(told).toEqual([true]);
    await vi.advanceTimersByTimeAsync(300000);
    expect(check).toHaveBeenCalledTimes(3); // ready: no more questions
    stop();
  });
  it('a real "no" turns it off, and it comes back by itself', async () => {
    const told: boolean[] = [];
    const check = vi.fn().mockResolvedValueOnce({ available: false }).mockResolvedValue({ available: true });
    watchSpeech(check, (a) => told.push(a));
    await vi.advanceTimersByTimeAsync(3000);
    expect(told).toEqual([false, true]);
  });
  it('stops asking when the page is left', async () => {
    const check = vi.fn().mockResolvedValue({ available: false });
    watchSpeech(check, () => undefined)();
    await vi.advanceTimersByTimeAsync(100000);
    expect(check).toHaveBeenCalledTimes(1);
  });
  it('says what to do when recording cannot start', () => {
    expect(micProblem({ name: 'NotAllowedError' })).toContain('allow the microphone');
    expect(micProblem({ name: 'NotFoundError' })).toContain('No microphone');
    expect(micProblem(null)).toContain('https');
  });
  it('names the recording after what it is (Safari: mp4)', () => {
    expect(recordingName('audio/mp4')).toBe('recording.mp4');
    expect(recordingName('audio/webm;codecs=opus')).toBe('recording.webm');
  });
  it('sends a recording again after a busy moment, not after a real refusal', async () => {
    const busy = vi.fn().mockRejectedValueOnce(new Error('The speech service is busy right now.')).mockResolvedValue('heard');
    const p = transcribeWithRetry(busy);
    await vi.advanceTimersByTimeAsync(2500);
    expect(await p).toBe('heard');
    const no = vi.fn().mockRejectedValue(new Error('Too many voice requests this hour.'));
    await expect(transcribeWithRetry(no)).rejects.toThrow('Too many');
    expect(no).toHaveBeenCalledTimes(1);
  });
});
