import type { ReceiptCreateRequest, VisitReceipt } from '../../types/receipt';
import { VisitGatewayError } from '../visits/visitGateway';
import type { ReceiptGateway } from './receiptGateway';
import { prepareReceiptUpload } from './receiptImage';

/** saved: the receipt and its file (if any); file-later: the receipt only. */
export type ReceiptSaveOutcome = 'saved' | 'file-later';

/** A save whose outcome is unknown may have happened: it is repeated once with the same key. */
function isUnknownOutcome(error: unknown): boolean {
  return error instanceof VisitGatewayError && error.kind === 'unknown-outcome';
}

async function createOnceRetried(gateway: ReceiptGateway, key: string, request: ReceiptCreateRequest): Promise<number> {
  try {
    return (await gateway.createReceipt(key, request)).id;
  } catch (error) {
    if (!isUnknownOutcome(error)) {
      throw error;
    }
    // The same key never makes a second receipt.
    return (await gateway.createReceipt(key, request)).id;
  }
}

async function uploadOnceRetried(gateway: ReceiptGateway, receiptId: number, file: File): Promise<boolean> {
  try {
    const upload = await prepareReceiptUpload(file);
    try {
      await gateway.uploadFile(receiptId, upload);
    } catch {
      await gateway.uploadFile(receiptId, upload);
    }
    return true;
  } catch {
    return false;
  }
}

/**
 * Saves one receipt: the receipt first (once more with the same key if the outcome is
 * unknown), then its file (twice at most). A receipt whose file could not be sent is still
 * saved. Throws only when the receipt itself was not saved.
 */
export async function saveReceipt(
  gateway: ReceiptGateway,
  key: string,
  request: ReceiptCreateRequest,
  file: File | null,
): Promise<ReceiptSaveOutcome> {
  const receiptId = await createOnceRetried(gateway, key, request);
  if (file && !(await uploadOnceRetried(gateway, receiptId, file))) {
    return 'file-later';
  }
  return 'saved';
}

/**
 * Saves the receipts of a visit that has been saved, each linked to the visit. The visit is
 * never undone by a receipt: the result is only a notice for the confirmation.
 */
export async function saveVisitReceipts(
  gateway: ReceiptGateway,
  visitId: number,
  receipts: VisitReceipt[],
): Promise<string> {
  let saved = 0;
  let fileLater = 0;
  let failed = 0;
  for (const receipt of receipts) {
    try {
      const outcome = await saveReceipt(gateway, receipt.key, { ...receipt.request, visit_id: visitId }, receipt.file);
      saved += 1;
      if (outcome === 'file-later') {
        fileLater += 1;
      }
    } catch {
      failed += 1;
    }
  }
  return describeVisitReceipts(saved, fileLater, failed);
}

/** For example: 2 kuittia tallennettu. Lisää kuva myöhemmin Kuittivarastossa. */
export function describeVisitReceipts(saved: number, fileLater: number, failed: number): string {
  const parts: string[] = [];
  if (saved === 1) {
    parts.push('Kuitti tallennettu.');
  } else if (saved > 1) {
    parts.push(`${saved} kuittia tallennettu.`);
  }
  if (fileLater > 0) {
    parts.push('Lisää kuva myöhemmin Kuittivarastossa.');
  }
  if (failed === 1) {
    parts.push('Yhtä kuittia ei voitu tallentaa. Lisää se Kuittivarastossa.');
  } else if (failed > 1) {
    parts.push(`${failed} kuittia ei voitu tallentaa. Lisää ne Kuittivarastossa.`);
  }
  return parts.join(' ');
}
