// Development preview of Kuittivarasto: synthetic receipts in memory, nothing is sent anywhere.
import type { ReceiptGateway } from '../features/receipts/receiptGateway';
import { monthRange } from '../features/receipts/receiptRules';
import type {
  ReceiptClientOption,
  ReceiptCreateRequest,
  ReceiptFilter,
  ReceiptPage,
  ReceiptPageKey,
  ReceiptRecord,
  ReceiptUpload,
} from '../types/receipt';

const PAGE_SIZE = 20;

const previewClients: ReceiptClientOption[] = [
  { id: 1, label: 'Aino' },
  { id: 2, label: 'Veikko' },
];

/** Receipts of a visit are linked to the visit's client in the preview by this table. */
const previewVisitClients: Record<number, number> = { 1: 1, 2: 2 };

let nextReceiptId = 3;
const usedKeys = new Map<string, number>();
const previewReceipts: ReceiptRecord[] = [
  {
    id: 2,
    expenseDate: '2026-12-02',
    amount: '18.40',
    category: 'customer',
    costClass: 'groceries',
    visitId: null,
    clientId: 1,
    hasFile: true,
    merchant: null,
    notes: null,
  },
  {
    id: 1,
    expenseDate: '2026-12-01',
    amount: '6.00',
    category: 'company',
    costClass: 'parking',
    visitId: null,
    clientId: null,
    hasFile: false,
    merchant: null,
    notes: null,
  },
];

function compareNewestFirst(first: ReceiptRecord, second: ReceiptRecord): number {
  if (first.expenseDate !== second.expenseDate) {
    return first.expenseDate < second.expenseDate ? 1 : -1;
  }
  return second.id - first.id;
}

function matches(receipt: ReceiptRecord, filter: ReceiptFilter): boolean {
  if (filter.noClient && (receipt.clientId !== null || receipt.visitId !== null)) {
    return false;
  }
  if (filter.clientId !== null && receipt.clientId !== filter.clientId) {
    return false;
  }
  if (filter.month !== null) {
    const range = monthRange(filter.month);
    if (range && (receipt.expenseDate < range.from || receipt.expenseDate > range.to)) {
      return false;
    }
  }
  return true;
}

function isAfter(receipt: ReceiptRecord, key: ReceiptPageKey): boolean {
  if (receipt.expenseDate !== key.expenseDate) {
    return receipt.expenseDate < key.expenseDate;
  }
  return receipt.id < key.id;
}

/** Sums cents exactly; the amounts are decimal strings. */
function sumAmounts(receipts: ReceiptRecord[]): string {
  let cents = 0;
  for (const receipt of receipts) {
    const [whole, fraction = '00'] = receipt.amount.split('.');
    cents += Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
  }
  return `${Math.floor(cents / 100)}.${String(cents % 100).padStart(2, '0')}`;
}

export const previewReceiptGateway: ReceiptGateway = {
  isPreview: true,
  // The preview follows the server: merchant, notes and files wait for the protection.
  protectedFieldsEnabled: false,

  async loadReceipts(filter: ReceiptFilter, after: ReceiptPageKey | null): Promise<ReceiptPage> {
    const matching: ReceiptRecord[] = [];
    for (const receipt of previewReceipts) {
      if (matches(receipt, filter)) {
        matching.push({ ...receipt });
      }
    }
    matching.sort(compareNewestFirst);

    const remaining: ReceiptRecord[] = [];
    for (const receipt of matching) {
      if (after === null || isAfter(receipt, after)) {
        remaining.push(receipt);
      }
    }
    const items = remaining.slice(0, PAGE_SIZE);
    let next: ReceiptPageKey | null = null;
    if (remaining.length > PAGE_SIZE) {
      const last = items[items.length - 1];
      next = { expenseDate: last.expenseDate, id: last.id };
    }

    const customer: ReceiptRecord[] = [];
    const company: ReceiptRecord[] = [];
    for (const receipt of matching) {
      if (receipt.category === 'customer') {
        customer.push(receipt);
      } else {
        company.push(receipt);
      }
    }
    return {
      items,
      next,
      totals: {
        count: matching.length,
        sum: sumAmounts(matching),
        customerSum: sumAmounts(customer),
        companySum: sumAmounts(company),
      },
    };
  },

  async loadClientOptions() {
    const options: ReceiptClientOption[] = [];
    for (const option of previewClients) {
      options.push({ ...option });
    }
    return options;
  },

  async createReceipt(idempotencyKey: string, request: ReceiptCreateRequest) {
    const existing = usedKeys.get(idempotencyKey);
    if (existing !== undefined) {
      return { id: existing };
    }
    nextReceiptId += 1;
    let clientId: number | null = request.client_id ?? null;
    if (request.visit_id !== undefined) {
      clientId = previewVisitClients[request.visit_id] ?? null;
    }
    previewReceipts.push({
      id: nextReceiptId,
      expenseDate: request.expense_date,
      amount: request.amount,
      category: request.category,
      costClass: request.cost_class ?? null,
      visitId: request.visit_id ?? null,
      clientId,
      hasFile: false,
      merchant: request.merchant ?? null,
      notes: request.notes ?? null,
    });
    usedKeys.set(idempotencyKey, nextReceiptId);
    return { id: nextReceiptId };
  },

  async uploadFile(receiptId: number, upload: ReceiptUpload) {
    for (const receipt of previewReceipts) {
      if (receipt.id === receiptId && upload.blob.size > 0) {
        receipt.hasFile = true;
      }
    }
  },

  async deleteReceipt(receiptId: number) {
    const index = previewReceipts.findIndex((receipt) => receipt.id === receiptId);
    if (index >= 0) {
      previewReceipts.splice(index, 1);
    }
  },
};
