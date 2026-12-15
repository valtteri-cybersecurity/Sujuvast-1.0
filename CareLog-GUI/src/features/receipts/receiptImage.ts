import type { ReceiptUpload } from '../../types/receipt';

/** The longer side of a camera photo after re-encoding. */
export const MAXIMUM_IMAGE_SIDE = 2048;
const JPEG_QUALITY = 0.85;

/** The size of an image scaled so that its longer side is at most MAXIMUM_IMAGE_SIDE. */
export function scaledSize(width: number, height: number): { width: number; height: number } {
  const longer = Math.max(width, height);
  if (longer <= MAXIMUM_IMAGE_SIDE) {
    return { width, height };
  }
  const ratio = MAXIMUM_IMAGE_SIDE / longer;
  return {
    width: Math.max(1, Math.round(width * ratio)),
    height: Math.max(1, Math.round(height * ratio)),
  };
}

/**
 * Prepares a chosen file for the upload. A photo is drawn on a canvas and saved again as
 * JPEG: this drops EXIF data such as the location and keeps the file small. A PDF is sent as
 * it is. The server checks and cleans every file again and does not trust this step.
 */
export async function prepareReceiptUpload(file: File): Promise<ReceiptUpload> {
  if (file.type === 'application/pdf') {
    return { blob: file, contentType: 'application/pdf' };
  }

  // The EXIF orientation is applied while decoding, before the canvas drops the EXIF data:
  // a portrait photo stays upright although the new file has no orientation tag.
  const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' });
  try {
    const size = scaledSize(bitmap.width, bitmap.height);
    const canvas = document.createElement('canvas');
    canvas.width = size.width;
    canvas.height = size.height;
    const context = canvas.getContext('2d');
    if (!context) {
      throw new Error('Kuvaa ei voitu käsitellä.');
    }
    context.drawImage(bitmap, 0, 0, size.width, size.height);
    const blob = await new Promise<Blob | null>((resolve) => {
      canvas.toBlob(resolve, 'image/jpeg', JPEG_QUALITY);
    });
    if (!blob) {
      throw new Error('Kuvaa ei voitu käsitellä.');
    }
    return { blob, contentType: 'image/jpeg' };
  } finally {
    bitmap.close();
  }
}
