import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelInfo } from '../types';

class MemoryStorage {
  private store = new Map<string, string>();

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.store.set(key, String(value));
  }
}

const model = (id: string): ModelInfo => ({
  id,
  object: 'model',
  created: 0,
  owned_by: 'openjarvis',
});

beforeEach(() => {
  vi.resetModules();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage =
    new MemoryStorage();
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage =
    undefined;
});

describe('setModels', () => {
  it('does not select an embedding-only model', async () => {
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([model('nomic-embed-text')]);

    expect(useAppStore.getState().selectedModel).toBe('');
  });

  it('clears a missing selection when no chat fallback exists', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('deleted-chat-model');

    useAppStore.getState().setModels([model('nomic-embed-text')]);

    expect(useAppStore.getState().selectedModel).toBe('');
  });

  it('replaces an embedding selection with an available chat model', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('all-minilm:latest');

    useAppStore.getState().setModels([
      model('all-minilm:latest'),
      model('qwen3.5:4b'),
    ]);

    expect(useAppStore.getState().selectedModel).toBe('qwen3.5:4b');
  });
});

describe('remembered model', () => {
  it('keeps a cloud model selected when the installed list does not include it', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('gemini-flash-lite-latest');
    useAppStore.getState().setModels([model('qwen2.5:3b')]);
    expect(useAppStore.getState().selectedModel).toBe('gemini-flash-lite-latest');
  });

  it('keeps an NVIDIA org/model id', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('nvidia/nemotron-3.5-lightning-30b-a3b');
    useAppStore.getState().setModels([model('qwen2.5:3b')]);
    expect(useAppStore.getState().selectedModel).toBe('nvidia/nemotron-3.5-lightning-30b-a3b');
  });

  it('comes back after a restart', async () => {
    const first = await import('./store');
    first.useAppStore.getState().setSelectedModel('gemini-flash-lite-latest');
    vi.resetModules();
    const { useAppStore } = await import('./store');
    expect(useAppStore.getState().selectedModel).toBe('gemini-flash-lite-latest');
    useAppStore.getState().setModels([model('qwen2.5:3b')]);
    expect(useAppStore.getState().selectedModel).toBe('gemini-flash-lite-latest');
  });
});
