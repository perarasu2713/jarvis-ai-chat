import { describe, expect, it } from 'vitest';
import { unzipSync, strFromU8 } from 'fflate';
import { isFolderUpload, packFolder, skipReason } from './folderUpload';

function file(name: string, body: string, opts: { unreadable?: boolean } = {}) {
  const f = new File([body], name.split('/').pop()!);
  if (opts.unreadable) Object.defineProperty(f, 'arrayBuffer', { value: () => Promise.reject(new DOMException('', 'NotReadableError')) });
  return { file: f, path: name };
}

describe('folder upload', () => {
  it('leaves out build output, caches, binaries and pictures', () => {
    expect(skipReason('app/build/x.flat', 10)).toBe('build/cache folder');
    expect(skipReason('app/.git/objects/ab/cd', 10)).toBe('build/cache folder');
    expect(skipReason('app/node_modules/react/index.js', 10)).toBe('build/cache folder');
    expect(skipReason('app/release.apk', 10)).toBe('binary');
    expect(skipReason('app/pubspec.lock', 10)).toBe('generated');
    expect(skipReason('app/assets/logo.png', 10)).toBe('image');
    expect(skipReason('app/data/huge.csv', 11 * 1024 * 1024)).toBe('too large');
    expect(skipReason('app/docs/thesis.pdf', 30 * 1024 * 1024)).toBe('');
    expect(skipReason('app/lib/main.dart', 400)).toBe('');
    expect(skipReason('app/report.pdf', 400)).toBe('');
  });

  it('knows a folder pick from loose files', () => {
    expect(isFolderUpload([new File(['a'], 'a.txt')])).toBe(false);
    expect(isFolderUpload([new File(['a'], 'a.txt')], ['proj/a.txt'])).toBe(true);
  });

  it('packs kept files with a tree, skipping unreadable ones instead of failing', async () => {
    const progress: number[] = [];
    const r = await packFolder(
      [
        file('shop/lib/main.dart', 'void main() {}'),
        file('shop/README.md', '# Shop'),
        file('shop/build/out.bin', 'x'),
        file('shop/lib/online_only.dart', 'x', { unreadable: true }),
      ],
      (d) => progress.push(d),
    );
    expect(r.name).toBe('shop');
    expect(r.zip.name).toBe('shop.jarvisfolder.zip');
    expect([r.included, r.skipped, r.unreadable]).toEqual([2, 1, 1]);
    const z = unzipSync(new Uint8Array(await r.zip.arrayBuffer()));
    expect(Object.keys(z).sort()).toEqual(['__folder_tree__.txt', 'shop/README.md', 'shop/lib/main.dart']);
    const tree = strFromU8(z['__folder_tree__.txt']);
    expect(tree).toContain('shop/build/out.bin');
    expect(tree).toContain('[skipped: build/cache folder]');
    expect(tree).toContain('online-only OneDrive');
    expect(progress[progress.length - 1]).toBe(3);
  });

  it('explains when nothing can be read', async () => {
    await expect(packFolder([file('p/a.dart', 'x', { unreadable: true })])).rejects.toThrow(/OneDrive/);
    await expect(packFolder([file('p/a.apk', 'x')])).rejects.toThrow(/no files Jarvis can read/);
  });
});

import { splitParts, uploadFolder, type FolderApi } from './folderUpload';

function bigFile(path: string, kb: number) {
  return { file: new File([new Uint8Array(kb * 1024).fill(97)], path.split('/').pop()!), path };
}

function fakeApi(opts: { failPartOnce?: number; failAlways?: boolean } = {}) {
  const calls: string[] = [];
  let parts = 0;
  const api: FolderApi = {
    start: async (name) => { calls.push(`start ${name}`); return 'f1'; },
    part: async () => {
      parts++;
      if (opts.failAlways || parts === opts.failPartOnce) { calls.push('part-fail'); throw new Error('net'); }
      calls.push('part');
    },
    finish: async (_id, tree) => { calls.push(`finish ${tree.split('\n').length}`); return { id: 'abc', chars: 10 }; },
  };
  return { api, calls };
}

describe('folder upload in parts', () => {
  it('splits big folders into parts of about 8 MB', () => {
    const picks = Array.from({ length: 30 }, (_, i) => bigFile(`p/f${i}.txt`, 1024)); // 30 x 1 MB
    expect(splitParts(picks).map((p) => p.length)).toEqual([8, 8, 8, 6]);
  });

  it('sends every part, retries a failed one, then finishes with the full tree', async () => {
    const picks = [...Array.from({ length: 20 }, (_, i) => bigFile(`proj/lib/f${i}.dart`, 1024)), bigFile('proj/build/x.bin', 1)];
    const { api, calls } = fakeApi({ failPartOnce: 2 });
    const status: string[] = [];
    const r = await uploadFolder(picks, api, (t) => status.push(t));
    expect(calls).toEqual(['start proj', 'part', 'part-fail', 'part', 'part', 'finish 21']);
    expect([r.id, r.read, r.skipped, r.failedParts]).toEqual(['abc', 20, 1, 0]);
    expect(status.some((s) => s.startsWith('Sending part 2 of 3'))).toBe(true);
  });

  it('reports unreadable files and explains when nothing could be sent', async () => {
    const ok = file('p/a.dart', 'void main(){}');
    const bad = file('p/b.dart', 'x', { unreadable: true });
    const r = await uploadFolder([ok, bad], fakeApi().api);
    expect([r.read, r.unreadable]).toEqual([1, 1]);
    await expect(uploadFolder([ok], fakeApi({ failAlways: true }).api)).rejects.toThrow(/Check that Jarvis is running/);
    await expect(uploadFolder([bad], fakeApi().api)).rejects.toThrow(/OneDrive/);
  });
});
