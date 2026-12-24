/**
 * Make big photos small before upload, so they send and get read faster.
 *
 * A phone photo is often 3–8 MB at 4000 px; the vision models only need
 * about 1600 px. Pictures under 600 KB, GIFs, SVGs and anything the browser
 * can't decode are sent unchanged. The original file name is kept (with a
 * .jpg ending when the format changes).
 */
const MAX_SIDE = 1600;
const SMALL_ENOUGH = 600 * 1024;
const SHRINKABLE = /^image\/(jpeg|png|webp|bmp|heic|heif)$/i;

export async function shrinkImage(file: File): Promise<File> {
  if (!SHRINKABLE.test(file.type) || file.size <= SMALL_ENOUGH) return file;
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
    const width = Math.round(bitmap.width * scale);
    const height = Math.round(bitmap.height * scale);
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    if (!ctx) return file;
    // white behind transparent PNGs, so JPEG doesn't turn them black
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, width, height);
    ctx.drawImage(bitmap, 0, 0, width, height);
    bitmap.close?.();
    const blob: Blob | null = await new Promise((resolve) =>
      canvas.toBlob(resolve, 'image/jpeg', 0.86),
    );
    if (!blob || blob.size >= file.size) return file;
    const name = file.name.replace(/\.(png|webp|bmp|heic|heif|jpe?g)$/i, '') + '.jpg';
    return new File([blob], name, { type: 'image/jpeg', lastModified: file.lastModified });
  } catch {
    return file;
  }
}
