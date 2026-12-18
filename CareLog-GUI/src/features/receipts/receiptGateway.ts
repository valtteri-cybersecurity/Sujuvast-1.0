import type {
  ReceiptClientOption,
  ReceiptCreateRequest,
  ReceiptFilter,
  ReceiptPage,
  ReceiptPageKey,
  ReceiptUpload,
} from '../../types/receipt';

/**
 * The only way the receipt views reach data (Kuittivarasto). Organization scope is fixed by
 * the implementation. Backend counterparts: GET and POST /v1/receipts, DELETE
 * /v1/receipts/{id}, PUT /v1/receipts/{id}/file. Errors are VisitGatewayError with a kind.
 */
export interface ReceiptGateway {
  /** True when nothing is sent to a server. The views say so after a save. */
  readonly isPreview: boolean;
  /**
   * Whether the merchant, the notes and files can be saved. They are encrypted by the server,
   * and until that protection is switched on the form leaves them out.
   */
  readonly protectedFieldsEnabled: boolean;
  /** One page, newest first; totals cover the whole filter. */
  loadReceipts(filter: ReceiptFilter, after: ReceiptPageKey | null): Promise<ReceiptPage>;
  loadClientOptions(): Promise<ReceiptClientOption[]>;
  /**
   * Saves a receipt once per key: the same key never makes a second receipt, so a request
   * whose outcome is unknown can be sent again with it.
   */
  createReceipt(idempotencyKey: string, request: ReceiptCreateRequest): Promise<{ id: number }>;
  uploadFile(receiptId: number, upload: ReceiptUpload): Promise<void>;
  deleteReceipt(receiptId: number): Promise<void>;
}
