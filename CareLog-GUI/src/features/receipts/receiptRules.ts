import type { ReceiptCategory, ReceiptCostClass, ReceiptCreateRequest } from '../../types/receipt';

/** The largest amount the backend accepts (DECIMAL(10,2)). */
const MAXIMUM_CENTS = 9999999999;
const MAXIMUM_MERCHANT_LENGTH = 120;
const MAXIMUM_NOTES_LENGTH = 500;

export const COST_CLASS_LABELS: Record<ReceiptCostClass, string> = {
  fuel: 'Polttoaine',
  groceries: 'Ruokaostokset',
  supplies: 'Tarvikkeet',
  parking: 'Pysäköinti',
  other: 'Muu',
};

export const COST_CLASSES: ReceiptCostClass[] = ['fuel', 'groceries', 'supplies', 'parking', 'other'];

export const CATEGORY_LABELS: Record<ReceiptCategory, string> = {
  customer: 'Asiakkaan ostos',
  company: 'Oma kulu',
};

/** The form as the user fills it. The amount is text with a decimal comma or point. */
export interface ReceiptDraft {
  merchant: string;
  amount: string;
  expenseDate: string;
  category: ReceiptCategory;
  clientId: number | null;
  visitId: number | null;
  costClass: ReceiptCostClass | null;
  notes: string;
}

export type ReceiptDraftErrors = Partial<Record<'merchant' | 'amount' | 'expenseDate' | 'clientId' | 'notes', string>>;

/** Today as YYYY-MM-DD in the local time of the device. */
export function todayText(now: Date = new Date()): string {
  const year = String(now.getFullYear());
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

export function emptyDraft(now: Date = new Date(), linkedToVisit = false): ReceiptDraft {
  // A receipt of a visit is most often a purchase for the client of the visit.
  let category: ReceiptCategory = 'company';
  if (linkedToVisit) {
    category = 'customer';
  }
  return {
    merchant: '',
    amount: '',
    expenseDate: todayText(now),
    category,
    clientId: null,
    visitId: null,
    costClass: null,
    notes: '',
  };
}

/**
 * Turns "12,50", "12.5" or "12" into "12.50". Returns null for anything else: no sign, no
 * thousands separator, at most two decimals, more than zero and at most 99 999 999,99.
 */
export function parseAmount(text: string): string | null {
  const value = text.trim().replace(',', '.');
  if (value === '' || value.length > 12) {
    return null;
  }
  const parts = value.split('.');
  if (parts.length > 2) {
    return null;
  }
  const whole = parts[0];
  let fraction = '';
  if (parts.length === 2) {
    fraction = parts[1];
  }
  if (whole === '' || fraction.length > 2 || (parts.length === 2 && fraction === '')) {
    return null;
  }
  for (const character of whole + fraction) {
    if (character < '0' || character > '9') {
      return null;
    }
  }
  const cents = Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
  if (!Number.isSafeInteger(cents) || cents < 1 || cents > MAXIMUM_CENTS) {
    return null;
  }
  const euros = Math.floor(cents / 100);
  const rest = String(cents % 100).padStart(2, '0');
  return `${euros}.${rest}`;
}

/** "12.50" -> "12,50 €" */
export function formatEuros(amount: string): string {
  const [whole, fraction = '00'] = amount.split('.');
  let grouped = '';
  let count = 0;
  for (let index = whole.length - 1; index >= 0; index -= 1) {
    grouped = whole[index] + grouped;
    count += 1;
    if (count % 3 === 0 && index > 0) {
      grouped = '\u00a0' + grouped;
    }
  }
  return `${grouped},${fraction.padEnd(2, '0').slice(0, 2)}\u00a0€`;
}

/** "2026-12-01" -> "1.12.2026" */
export function formatDay(isoDate: string): string {
  const [year, month, day] = isoDate.split('-');
  if (!year || !month || !day) {
    return isoDate;
  }
  return `${Number(day)}.${Number(month)}.${year}`;
}

/** The first and last day of a YYYY-MM month, or null for a malformed month. */
export function monthRange(month: string): { from: string; to: string } | null {
  const [yearText, monthText] = month.split('-');
  const year = Number(yearText);
  const monthNumber = Number(monthText);
  if (!Number.isInteger(year) || !Number.isInteger(monthNumber) || monthNumber < 1 || monthNumber > 12) {
    return null;
  }
  const lastDay = new Date(year, monthNumber, 0).getDate();
  const monthPart = String(monthNumber).padStart(2, '0');
  return { from: `${year}-${monthPart}-01`, to: `${year}-${monthPart}-${String(lastDay).padStart(2, '0')}` };
}

/** YYYY-MM-DD of a real calendar day. */
export function isIsoDate(value: string): boolean {
  if (value.length !== 10 || value[4] !== '-' || value[7] !== '-') {
    return false;
  }
  for (let index = 0; index < value.length; index += 1) {
    const character = value[index];
    if (index !== 4 && index !== 7 && (character < '0' || character > '9')) {
      return false;
    }
  }
  const range = monthRange(value.slice(0, 7));
  if (range === null) {
    return false;
  }
  const day = Number(value.slice(8));
  return day >= 1 && day <= Number(range.to.slice(8));
}

function hasNullCharacter(value: string): boolean {
  return value.includes('\u0000');
}

/**
 * Checks the draft and builds the request. Merchant and notes are sent only when the
 * protected fields are enabled; otherwise they are never part of the request. A receipt linked
 * to a visit names no client: the client comes from the visit, whose id is added when the
 * visit has been saved.
 */
export function buildReceiptRequest(
  draft: ReceiptDraft,
  protectedFieldsEnabled: boolean,
  linkedToVisit = false,
): { errors: ReceiptDraftErrors; request: ReceiptCreateRequest | null } {
  const errors: ReceiptDraftErrors = {};

  const amount = parseAmount(draft.amount);
  if (amount === null) {
    errors.amount = 'Anna summa, esimerkiksi 12,50.';
  }
  if (!isIsoDate(draft.expenseDate)) {
    errors.expenseDate = 'Valitse päivä.';
  }
  if (!linkedToVisit && draft.category === 'customer' && draft.clientId === null && draft.visitId === null) {
    errors.clientId = 'Valitse asiakas.';
  }

  const merchant = draft.merchant.trim();
  const notes = draft.notes.trim();
  if (protectedFieldsEnabled) {
    if (merchant.length > MAXIMUM_MERCHANT_LENGTH || hasNullCharacter(merchant)) {
      errors.merchant = 'Ostopaikka saa olla enintään 120 merkkiä.';
    }
    if (notes.length > MAXIMUM_NOTES_LENGTH || hasNullCharacter(notes)) {
      errors.notes = 'Muistiinpano saa olla enintään 500 merkkiä.';
    }
  }

  if (Object.keys(errors).length > 0 || amount === null) {
    return { errors, request: null };
  }

  const request: ReceiptCreateRequest = {
    expense_date: draft.expenseDate,
    amount,
    category: draft.category,
  };
  if (draft.costClass !== null) {
    request.cost_class = draft.costClass;
  }
  if (draft.visitId !== null) {
    request.visit_id = draft.visitId;
  } else if (draft.clientId !== null && !linkedToVisit) {
    request.client_id = draft.clientId;
  }
  if (protectedFieldsEnabled) {
    if (merchant) {
      request.merchant = merchant;
    }
    if (notes) {
      request.notes = notes;
    }
  }
  return { errors, request };
}

/** A new idempotency key for one receipt; kept for the retry of the same receipt. */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}
