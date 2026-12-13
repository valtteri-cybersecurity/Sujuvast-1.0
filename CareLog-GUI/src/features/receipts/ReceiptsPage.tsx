import { useCallback, useEffect, useState } from 'react';
import { Paperclip, Plus, ReceiptText } from 'lucide-react';
import { Button } from '../../components/Button';
import { FormField } from '../../components/FormField';
import { PageContainer } from '../../components/PageContainer';
import { PageHeader } from '../../components/PageHeader';
import { StatusBanner } from '../../components/StatusBanner';
import type {
  ReceiptClientOption,
  ReceiptCreateRequest,
  ReceiptFilter,
  ReceiptPage,
  ReceiptRecord,
} from '../../types/receipt';
import { PREVIEW_SAVE_NOTICE } from '../directory/directoryRules';
import { VisitGatewayError } from '../visits/visitGateway';
import { ReceiptForm } from './ReceiptForm';
import type { ReceiptGateway } from './receiptGateway';
import { prepareReceiptUpload } from './receiptImage';
import { formatDay, formatEuros, newIdempotencyKey } from './receiptRules';

const ALL_CLIENTS = 'all';
const NO_CLIENT = 'none';

export const RECEIPT_SAVED_MESSAGE = 'Kuitti tallennettu.';
export const RECEIPT_FILE_LATER_MESSAGE = 'Kuitti tallennettu. Lisää kuva myöhemmin.';
export const RECEIPT_SAVE_ERROR_MESSAGE = 'Kuittia ei voitu tallentaa. Yritä uudelleen.';
export const RECEIPT_LOAD_ERROR_MESSAGE = 'Kuitteja ei voitu ladata. Yritä uudelleen.';

interface ReceiptsPageProps {
  gateway: ReceiptGateway;
}

/** A save whose outcome is unknown may have happened: it is repeated once with the same key. */
function isUnknownOutcome(error: unknown): boolean {
  return error instanceof VisitGatewayError && error.kind === 'unknown-outcome';
}

function rowText(receipt: ReceiptRecord): string {
  const parts: string[] = [];
  if (receipt.merchant) {
    parts.push(receipt.merchant);
  }
  parts.push(formatDay(receipt.expenseDate));
  return parts.join(' · ');
}

function countText(count: number): string {
  if (count === 1) {
    return '1 kuitti';
  }
  return `${count} kuittia`;
}

/** Kuittivarasto: the receipts of the signed-in worker, newest first. */
export function ReceiptsPage({ gateway }: ReceiptsPageProps) {
  const [filter, setFilter] = useState<ReceiptFilter>({ clientId: null, noClient: false, month: null });
  const [page, setPage] = useState<ReceiptPage | null>(null);
  const [items, setItems] = useState<ReceiptRecord[]>([]);
  const [loadFailed, setLoadFailed] = useState(false);
  const [clients, setClients] = useState<ReceiptClientOption[]>([]);
  const [isAdding, setIsAdding] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const loadFirstPage = useCallback(async () => {
    try {
      const loaded = await gateway.loadReceipts(filter, null);
      setPage(loaded);
      setItems(loaded.items);
      setLoadFailed(false);
    } catch {
      setLoadFailed(true);
    }
  }, [gateway, filter]);

  useEffect(() => {
    loadFirstPage();
  }, [loadFirstPage]);

  useEffect(() => {
    let active = true;
    gateway
      .loadClientOptions()
      .then((options) => {
        if (active) {
          setClients(options);
        }
      })
      .catch(() => {
        if (active) {
          setClients([]);
        }
      });
    return () => {
      active = false;
    };
  }, [gateway]);

  async function loadMore() {
    if (!page || !page.next) {
      return;
    }
    try {
      const loaded = await gateway.loadReceipts(filter, page.next);
      setPage(loaded);
      setItems((current) => [...current, ...loaded.items]);
    } catch {
      setLoadFailed(true);
    }
  }

  function changeClient(value: string) {
    if (value === ALL_CLIENTS) {
      setFilter({ ...filter, clientId: null, noClient: false });
    } else if (value === NO_CLIENT) {
      setFilter({ ...filter, clientId: null, noClient: true });
    } else {
      setFilter({ ...filter, clientId: Number(value), noClient: false });
    }
  }

  async function createOnceRetried(key: string, request: ReceiptCreateRequest): Promise<number> {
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

  async function uploadOnceRetried(receiptId: number, file: File): Promise<boolean> {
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

  async function save(request: ReceiptCreateRequest, file: File | null) {
    if (isSaving) {
      return;
    }
    setIsSaving(true);
    setSaveError(null);
    const key = newIdempotencyKey();
    try {
      const receiptId = await createOnceRetried(key, request);
      let text = RECEIPT_SAVED_MESSAGE;
      if (file) {
        const uploaded = await uploadOnceRetried(receiptId, file);
        if (!uploaded) {
          text = RECEIPT_FILE_LATER_MESSAGE;
        }
      }
      if (gateway.isPreview) {
        text = `${text} ${PREVIEW_SAVE_NOTICE}`;
      }
      setMessage(text);
      setIsAdding(false);
      await loadFirstPage();
    } catch {
      setSaveError(RECEIPT_SAVE_ERROR_MESSAGE);
      // The list is loaded again, so that it shows whether the receipt was saved after all.
      await loadFirstPage();
    } finally {
      setIsSaving(false);
    }
  }

  let clientValue = ALL_CLIENTS;
  if (filter.noClient) {
    clientValue = NO_CLIENT;
  } else if (filter.clientId !== null) {
    clientValue = String(filter.clientId);
  }

  let banner = null;
  if (message) {
    banner = <StatusBanner variant="info" message={message} onDismiss={() => setMessage(null)} />;
  }

  let content = null;
  if (isAdding) {
    content = (
      <ReceiptForm
        protectedFieldsEnabled={gateway.protectedFieldsEnabled}
        clientOptions={clients}
        isSaving={isSaving}
        saveError={saveError}
        onSave={save}
        onCancel={() => {
          setSaveError(null);
          setIsAdding(false);
        }}
      />
    );
  } else {
    let summary = null;
    if (page) {
      summary = (
        <p className="receipts__summary">
          {countText(page.totals.count)} · {formatEuros(page.totals.sum)}
        </p>
      );
    }

    let list = null;
    if (loadFailed) {
      list = <StatusBanner variant="error" message={RECEIPT_LOAD_ERROR_MESSAGE} />;
    } else if (page) {
      list = (
        <ul className="receipts__list" aria-label="Kuitit">
          {items.map((receipt) => (
            <li key={receipt.id} className="receipts__row">
              <span className="receipts__row-text">{rowText(receipt)}</span>
              <span className="receipts__row-amount">{formatEuros(receipt.amount)}</span>
              {receipt.hasFile ? <Paperclip className="receipts__clip" aria-label="Kuva liitetty" /> : null}
            </li>
          ))}
        </ul>
      );
    }

    let more = null;
    if (page && page.next && !loadFailed) {
      more = (
        <Button type="button" variant="secondary" className="receipts__more" onClick={loadMore} fullWidth>
          Näytä lisää
        </Button>
      );
    }

    content = (
      <>
        <Button
          type="button"
          variant="brand"
          icon={Plus}
          className="receipts__add"
          fullWidth
          onClick={() => {
            setMessage(null);
            setIsAdding(true);
          }}
        >
          Lisää kuitti
        </Button>
        <div className="receipts__filters">
          <FormField id="receipts-client" label="Asiakas">
            <select
              id="receipts-client"
              className="receipt-input"
              value={clientValue}
              onChange={(event) => changeClient(event.target.value)}
            >
              <option value={ALL_CLIENTS}>Kaikki asiakkaat</option>
              <option value={NO_CLIENT}>Ilman asiakasta</option>
              {clients.map((option) => (
                <option key={option.id} value={String(option.id)}>
                  {option.label}
                </option>
              ))}
            </select>
          </FormField>
          <FormField id="receipts-month" label="Kuukausi">
            <input
              id="receipts-month"
              className="receipt-input"
              type="month"
              value={filter.month ?? ''}
              onChange={(event) => {
                const value = event.target.value;
                setFilter({ ...filter, month: value === '' ? null : value });
              }}
            />
          </FormField>
        </div>
        {summary}
        {list}
        {more}
      </>
    );
  }

  return (
    <PageContainer width="compact" header={<PageHeader title="Kuittivarasto" icon={ReceiptText} />}>
      <div className="receipts">
        {banner}
        {content}
      </div>
    </PageContainer>
  );
}
