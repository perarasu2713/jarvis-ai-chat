/**
 * Upload a whole folder as ONE item.
 *
 * Big project folders hold thousands of files that don't help answer
 * questions (build output, caches, .git, binaries). Those are left out (but
 * still listed in the folder tree). Every other file is read on its own, so
 * one unreadable file (for example a OneDrive "online-only" file) is skipped
 * instead of failing the upload. The rest is packed into one zip, which the
 * server reads as a single searchable folder.
 */
import { zip, zipSync, strToU8 } from 'fflate';

/** Folders that never help: build output, dependencies, caches, version control. */
const SKIP_DIRS = new Set([
  '.git', '.svn', '.hg', 'node_modules', 'bower_components', '.dart_tool', 'build', 'dist', 'out',
  '.next', '.nuxt', '.svelte-kit', '.angular', '.gradle', '.idea', '.vscode', '.vs', '__pycache__',
  '.pytest_cache', '.mypy_cache', '.ruff_cache', '.tox', 'venv', '.venv', 'env', '.env', 'site-packages',
  'Pods', 'DerivedData', '.cxx', '.externalNativeBuild', 'target', 'bin', 'obj', '.cache', 'coverage',
  '.terraform', '.serverless', 'vendor', '.expo', '.pub-cache', '.fvm', 'ephemeral', '.plugin_symlinks',
]);

/** Files with no readable text, or generated noise. */
const SKIP_EXT = new Set([
  'apk', 'aab', 'ipa', 'exe', 'dll', 'so', 'dylib', 'a', 'lib', 'o', 'obj', 'class', 'jar', 'war', 'pyc',
  'pyo', 'bin', 'dat', 'db', 'sqlite', 'sqlite3', 'iso', 'img', 'dmg', 'msi', 'flat', 'dex', 'keystore',
  'jks', 'p12', 'pem', 'key', 'lock', 'tar', 'gz', 'tgz', 'bz2', 'xz', '7z', 'rar', 'mp3', 'mp4', 'mov',
  'avi', 'mkv', 'wav', 'flac', 'ogg', 'm4a', 'webm', 'ttf', 'otf', 'woff', 'woff2', 'eot', 'ico', 'icns',
  'psd', 'ai', 'sketch', 'fig', 'map', 'min.js', 'pdb', 'idb', 'ds_store', 'log', 'tmp', 'swp',
]);
const SKIP_NAMES = new Set(['package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'pubspec.lock', 'podfile.lock', '.ds_store', 'thumbs.db']);
const IMAGE_EXT = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg', 'heic']);

/** Biggest single file read: documents can be big, plain text files over
 *  10 MB are logs or data dumps. */
const MAX_FILE = 10 * 1024 * 1024;
const MAX_DOC = 40 * 1024 * 1024;
const DOC_EXT = new Set(['pdf', 'docx', 'pptx', 'xlsx', 'doc', 'ppt', 'xls', 'odt', 'ods', 'odp', 'epub']);
/** Most bytes read in total (a whole project's source and documents). */
const MAX_TOTAL = 500 * 1024 * 1024;
/** Each part sent to the server: about this many bytes, at most this many files. */
const PART_BYTES = 8 * 1024 * 1024;
const PART_FILES = 400;

export interface FolderPick {
  file: File;
  path: string;
}

export interface FolderResult {
  name: string;
  zip: File;
  included: number;
  skipped: number;
  unreadable: number;
}

export function relPath(f: File, given?: string): string {
  return (given || (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name).replace(/\\/g, '/');
}

/** Files from a folder pick or drop: they carry a path with a "/". */
export function isFolderUpload(files: File[], paths?: string[]): boolean {
  return files.length > 0 && files.some((f, i) => relPath(f, paths?.[i]).includes('/'));
}

function extOf(path: string): string {
  const base = path.split('/').pop()!.toLowerCase();
  if (base.endsWith('.min.js')) return 'min.js';
  const i = base.lastIndexOf('.');
  return i > 0 ? base.slice(i + 1) : '';
}

/** Why a file is left out ('' = keep). */
export function skipReason(path: string, size: number): string {
  const parts = path.split('/');
  const base = parts[parts.length - 1].toLowerCase();
  if (parts.slice(0, -1).some((p) => SKIP_DIRS.has(p))) return 'build/cache folder';
  if (SKIP_NAMES.has(base)) return 'generated';
  const ext = extOf(path);
  if (SKIP_EXT.has(ext)) return 'binary';
  if (IMAGE_EXT.has(ext)) return 'image';
  if (size > (DOC_EXT.has(ext) ? MAX_DOC : MAX_FILE)) return 'too large';
  return '';
}

function human(n: number): string {
  return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`;
}

/** Pack in a background worker (page stays smooth); if workers aren't
 *  allowed or fail, pack here instead, so it never hangs. */
async function packEntries(entries: Record<string, Uint8Array>): Promise<Uint8Array> {
  try {
    return await new Promise<Uint8Array>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('worker timeout')), 20000);
      try {
        zip(entries, { level: 6 }, (err, data) => {
          clearTimeout(timer);
          if (err) reject(err);
          else resolve(data);
        });
      } catch (e) {
        clearTimeout(timer);
        reject(e);
      }
    });
  } catch {
    return zipSync(entries, { level: 6 });
  }
}

export interface FolderPlan {
  name: string;
  keep: FolderPick[];
  tree: string[];
  skipped: number;
}

/** Which files to send (from names and sizes only: nothing is read yet). */
export function planFolder(picks: FolderPick[]): FolderPlan {
  const name = picks[0]?.path.split('/')[0] || 'folder';
  const keep: FolderPick[] = [];
  const tree: string[] = [];
  let budget = MAX_TOTAL;
  for (const p of picks.slice().sort((a, b) => a.path.localeCompare(b.path))) {
    let why = skipReason(p.path, p.file.size);
    if (!why && p.file.size > budget) why = 'folder too large';
    if (why) {
      tree.push(`${p.path}  (${human(p.file.size)}) [skipped: ${why}]`);
    } else {
      keep.push(p);
      budget -= p.file.size;
      tree.push(`${p.path}  (${human(p.file.size)})`);
    }
  }
  return { name, keep, tree, skipped: picks.length - keep.length };
}

/** Split the files into parts of about PART_BYTES. */
export function splitParts(keep: FolderPick[]): FolderPick[][] {
  const parts: FolderPick[][] = [];
  let cur: FolderPick[] = [];
  let bytes = 0;
  for (const p of keep) {
    if (cur.length && (bytes + p.file.size > PART_BYTES || cur.length >= PART_FILES)) {
      parts.push(cur);
      cur = [];
      bytes = 0;
    }
    cur.push(p);
    bytes += p.file.size;
  }
  if (cur.length) parts.push(cur);
  return parts;
}

/** Read one part's files (one failure never stops the rest) and zip them. */
export async function packPart(
  part: FolderPick[],
  onRead?: () => void,
): Promise<{ zip: Uint8Array; read: number; unreadable: string[] }> {
  const entries: Record<string, Uint8Array> = {};
  const unreadable: string[] = [];
  const queue = part.slice();
  const worker = async () => {
    for (let p = queue.shift(); p; p = queue.shift()) {
      try {
        entries[p.path] = new Uint8Array(await p.file.arrayBuffer());
      } catch {
        unreadable.push(p.path);
      }
      onRead?.();
    }
  };
  await Promise.all(Array.from({ length: 8 }, worker));
  const read = Object.keys(entries).length;
  return { zip: read ? await packEntries(entries) : new Uint8Array(), read, unreadable };
}

export interface FolderApi {
  start: (name: string) => Promise<string>;
  part: (folderId: string, zip: Blob) => Promise<void>;
  finish: (folderId: string, tree: string) => Promise<{ id?: string; chars?: number; warning?: string; error?: string }>;
}

export interface FolderUploadResult {
  name: string;
  id: string;
  chars: number;
  read: number;
  skipped: number;
  unreadable: number;
  failedParts: number;
  warning?: string;
}

/**
 * Send a folder in parts and get back one folder item.
 * onStatus gets short progress text for the chip.
 */
export async function uploadFolder(
  picks: FolderPick[],
  api: FolderApi,
  onStatus?: (text: string) => void,
): Promise<FolderUploadResult> {
  const plan = planFolder(picks);
  if (!plan.keep.length) {
    throw new Error(`${plan.name} has no files Jarvis can read (only build output, binaries or pictures).`);
  }
  const parts = splitParts(plan.keep);
  const folderId = await api.start(plan.name);
  let done = 0;
  let read = 0;
  let failedParts = 0;
  const unreadable = new Set<string>();
  for (let i = 0; i < parts.length; i++) {
    const packed = await packPart(parts[i], () => {
      done++;
      if (done % 10 === 0 || done === plan.keep.length) onStatus?.(`Reading ${done} of ${plan.keep.length} files…`);
    });
    packed.unreadable.forEach((p) => unreadable.add(p));
    if (!packed.read) continue;
    if (parts.length > 1) onStatus?.(`Sending part ${i + 1} of ${parts.length}…`);
    const blob = new Blob([packed.zip as Uint8Array<ArrayBuffer>], { type: 'application/zip' });
    let ok = false;
    for (let attempt = 0; attempt < 2 && !ok; attempt++) {
      try {
        await api.part(folderId, blob);
        ok = true;
      } catch (e) {
        if (attempt === 1) {
          failedParts++;
          console.warn('Folder part failed', e);
        } else {
          await new Promise((r) => setTimeout(r, 800));
        }
      }
    }
    if (ok) read += packed.read;
  }
  if (!read) {
    throw new Error(
      unreadable.size
        ? `None of the files in ${plan.name} could be opened. If it is in OneDrive, right-click the folder and choose "Always keep on this device", then try again.`
        : `Couldn't send ${plan.name} to Jarvis. Check that Jarvis is running and try again.`,
    );
  }
  const tree = plan.tree.map((line) => {
    const path = line.split('  (')[0];
    return unreadable.has(path) ? `${line} [skipped: couldn't be opened]` : line;
  });
  onStatus?.('Finishing…');
  const r = await api.finish(folderId, tree.join('\n'));
  if (!r.id) throw new Error(r.error || `Couldn't finish uploading ${plan.name}.`);
  return {
    name: plan.name,
    id: r.id,
    chars: r.chars || 0,
    read,
    skipped: plan.skipped,
    unreadable: unreadable.size,
    failedParts,
    warning: r.warning,
  };
}

/** Older single-zip packing (kept for tests and small folders). */
export async function packFolder(
  picks: FolderPick[],
  onProgress?: (done: number, total: number) => void,
): Promise<FolderResult> {
  const plan = planFolder(picks);
  const all = await packPart(plan.keep, (() => {
    let n = 0;
    return () => onProgress?.(++n, plan.keep.length);
  })());
  if (!all.read) {
    throw new Error(
      plan.keep.length
        ? `None of the files in ${plan.name} could be read. If it is in OneDrive, right-click the folder and choose "Always keep on this device", then try again.`
        : `${plan.name} has no files Jarvis can read (only build output, binaries or pictures).`,
    );
  }
  const unread = new Set(all.unreadable);
  const tree = plan.tree.map((l) => (unread.has(l.split('  (')[0]) ? `${l} [skipped: could not be read, maybe an online-only OneDrive file]` : l));
  // rebuild with the tree inside
  const entries: Record<string, Uint8Array> = {};
  const { unzipSync } = await import('fflate');
  Object.assign(entries, unzipSync(all.zip));
  entries['__folder_tree__.txt'] = strToU8(tree.join('\n'));
  const zipped = await packEntries(entries);
  return {
    name: plan.name,
    zip: new File([zipped as Uint8Array<ArrayBuffer>], `${plan.name}.jarvisfolder.zip`, { type: 'application/zip' }),
    included: all.read,
    skipped: plan.skipped,
    unreadable: all.unreadable.length,
  };
}
