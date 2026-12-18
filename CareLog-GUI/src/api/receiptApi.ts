// HTTP implementation of the receipt gateway (Kuittivarasto), /api/v1/receipts. It is connected
// once authentication provides a session and the selected organization.
import type { ReceiptGateway } from '../features/receipts/receiptGateway';
import { monthRange } from '../features/receipts/receiptRules';
import { VisitGatewayError } from '../features/visits/visitGateway';
import type {
  ReceiptCategory,
  ReceiptClientOption,
  ReceiptCostClass,
  ReceiptCreateRequest,
  ReceiptFilter,
  ReceiptPage,
  ReceiptPageKey,
  ReceiptRecord,
  ReceiptUpload,
} from '../types/receipt';
import { asRow, asRows, createOrganizationRequests, isValidId, textOrNull } from './organizationRequests';

const COST_CLASSES: ReceiptCostClass[] = ['fuel', 'groceries', 'supplies', 'parking', 'other'];

function decimalText(value: unknown): string {
  // The backend sends Decimal values as JSON strings ("12.50").
  if (typeof value !== 'string' || value === '') {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

function dateText(value: unknown): string {
  if (typeof value !== 'string' || value.length !== 10) {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

function optionalId(value: unknown): number | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (!isValidId(value)) {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

function toReceiptRecord(value: unknown): ReceiptRecord {
  const row = asRow(value);
  if (!isValidId(row.id)) {
    throw new VisitGatewayError('unavailable');
  }
  if (row.category !== 'customer' && row.category !== 'company') {
    throw new VisitGatewayError('unavailable');
  }
  let costClass: ReceiptCostClass | null = null;
  if (row.cost_class !== null && row.cost_class !== undefined) {
    if (!COST_CLASSES.includes(row.cost_class as ReceiptCostClass)) {
      throw new VisitGatewayError('unavailable');
    }
    costClass = row.cost_class as ReceiptCostClass;
  }
  return {
    id: row.id,
    expenseDate: dateText(row.expense_date),
    amount: decimalText(row.amount),
    category: row.category as ReceiptCategory,
    costClass,
    visitId: optionalId(row.visit_id),
    clientId: optionalId(row.client_id),
    hasFile: row.has_file === true,
    merchant: textOrNull(row.merchant),
    notes: textOrNull(row.notes),
  };
}

function toPage(value: unknown): ReceiptPage {
  const body = asRow(value);
  const items: ReceiptRecord[] = [];
  for (const item of asRows(body.items)) {
    items.push(toReceiptRecord(item));
  }
  let next: ReceiptPageKey | null = null;
  if (body.next_after !== null && body.next_after !== undefined) {
    const key = asRow(body.next_after);
    if (!isValidId(key.id)) {
      throw new VisitGatewayError('unavailable');
    }
    next = { expenseDate: dateText(key.expense_date), id: key.id };
  }
  const totals = asRow(body.totals);
  if (typeof totals.count !== 'number' || !Number.isInteger(totals.count) || totals.count < 0) {
    throw new VisitGatewayError('unavailable');
  }
  return {
    items,
    next,
    totals: {
      count: totals.count,
      sum: decimalText(totals.sum),
      customerSum: decimalText(totals.customer_sum),
      companySum: decimalText(totals.company_sum),
    },
  };
}

/** The query of one list page. Only fixed names; every value is encoded. */
export function receiptListQuery(filter: ReceiptFilter, after: ReceiptPageKey | null): string {
  const parameters = new URLSearchParams();
  if (filter.noClient) {
    parameters.set('no_client', 'true');
  } else if (filter.clientId !== null) {
    parameters.set('client_id', String(filter.clientId));
  }
  if (filter.month !== null) {
    const range = monthRange(filter.month);
    if (range) {
      parameters.set('date_from', range.from);
      parameters.set('date_to', range.to);
    }
  }
  if (after !== null) {
    parameters.set('after_date', after.expenseDate);
    parameters.set('after_id', String(after.id));
  }
  parameters.set('limit', '20');
  return parameters.toString();
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 * protectedFieldsEnabled stays false until the server's protection of merchant, notes and
 * files is switched on (the server refuses them before that).
 */
export function createHttpReceiptGateway(organizationId: number, protectedFieldsEnabled = false): ReceiptGateway {
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,
    protectedFieldsEnabled,

    async loadReceipts(filter: ReceiptFilter, after: ReceiptPageKey | null) {
      return toPage(await requests.read<unknown>(`/v1/receipts?${receiptListQuery(filter, after)}`));
    },

    async loadClientOptions() {
      // Only the id and the name that the chooser shows are kept.
      const rows = asRows(await requests.read<unknown>('/v1/clients'));
      const options: ReceiptClientOption[] = [];
      for (const row of rows) {
        if (!isValidId(row.id)) {
          throw new VisitGatewayError('unavailable');
        }
        if (row.archived_at !== null && row.archived_at !== undefined) {
          continue;
        }
        const first = textOrNull(row.first_name) ?? '';
        const last = textOrNull(row.last_name) ?? '';
        options.push({ id: row.id, label: `${first} ${last}`.trim() });
      }
      return options;
    },

    async createReceipt(idempotencyKey: string, request: ReceiptCreateRequest) {
      const response = await requests.write<unknown>(
        '/v1/receipts', 'POST', request,
        { 'Idempotency-Key': idempotencyKey },
      );
      if (typeof response !== 'object' || response === null || Array.isArray(response)) {
        throw new VisitGatewayError('unknown-outcome');
      }
      const created = response as Record<string, unknown>;
      // A save without a returned id cannot be confirmed.
      if (!isValidId(created.id)) {
        throw new VisitGatewayError('unknown-outcome');
      }
      return { id: created.id };
    },

    async uploadFile(receiptId: number, upload: ReceiptUpload) {
      if (!isValidId(receiptId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.upload(`/v1/receipts/${receiptId}/file`, upload.blob, upload.contentType);
    },

    async deleteReceipt(receiptId: number) {
      if (!isValidId(receiptId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.write<void>(`/v1/receipts/${receiptId}`, 'DELETE', undefined);
    },
  };
}
