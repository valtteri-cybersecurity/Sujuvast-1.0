/** customer = asiakkaan ostos, company = oma yrityskulu. */
export type ReceiptCategory = 'customer' | 'company';

/** The optional cost class ("Kululuokka"); the list is the backend's (owner decides). */
export type ReceiptCostClass = 'fuel' | 'groceries' | 'supplies' | 'parking' | 'other';

/** One receipt as the list and the details show it. Amounts are decimal strings ("12.50"). */
export interface ReceiptRecord {
  id: number;
  expenseDate: string;
  amount: string;
  category: ReceiptCategory;
  costClass: ReceiptCostClass | null;
  visitId: number | null;
  clientId: number | null;
  hasFile: boolean;
  merchant: string | null;
  notes: string | null;
}

export interface ReceiptTotals {
  count: number;
  sum: string;
  customerSum: string;
  companySum: string;
}

export interface ReceiptPageKey {
  expenseDate: string;
  id: number;
}

export interface ReceiptPage {
  items: ReceiptRecord[];
  next: ReceiptPageKey | null;
  totals: ReceiptTotals;
}

/** clientId null with noClient false means every client. */
export interface ReceiptFilter {
  clientId: number | null;
  noClient: boolean;
  /** YYYY-MM, or null for every month. */
  month: string | null;
}

/** A new receipt as the form sends it. The amount uses a decimal point. */
export interface ReceiptCreateRequest {
  expense_date: string;
  amount: string;
  category: ReceiptCategory;
  cost_class?: ReceiptCostClass;
  visit_id?: number;
  client_id?: number;
  merchant?: string;
  notes?: string;
}

/** A client the receipt can name. Only an id and a display name; never more of the client. */
export interface ReceiptClientOption {
  id: number;
  label: string;
}

/** A file ready to send: a camera photo already re-encoded as JPEG. */
export interface ReceiptUpload {
  blob: Blob;
  contentType: 'image/jpeg' | 'image/png' | 'application/pdf';
}

/**
 * A receipt added in the visit completion. It is saved, linked to the visit, only after the
 * visit itself was saved; its key keeps a repeated save from making a second receipt.
 */
export interface VisitReceipt {
  key: string;
  request: ReceiptCreateRequest;
  file: File | null;
}
