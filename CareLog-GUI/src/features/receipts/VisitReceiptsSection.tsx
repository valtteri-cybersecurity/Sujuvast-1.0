import { useState } from 'react';
import { Paperclip, Plus, X } from 'lucide-react';
import { Button } from '../../components/Button';
import type { ReceiptCreateRequest, VisitReceipt } from '../../types/receipt';
import { ReceiptForm } from './ReceiptForm';
import { formatDay, formatEuros, newIdempotencyKey } from './receiptRules';

interface VisitReceiptsSectionProps {
  /** Merchant, notes and files only while the server can protect them. */
  protectedFieldsEnabled: boolean;
  receipts: VisitReceipt[];
  disabled: boolean;
  onChange: (receipts: VisitReceipt[]) => void;
}

/**
 * Kuitit of the visit completion. Any number of receipts can be added; they are saved, linked
 * to the visit, only after the visit itself was saved, so a receipt never blocks the visit.
 */
export function VisitReceiptsSection({ protectedFieldsEnabled, receipts, disabled, onChange }: VisitReceiptsSectionProps) {
  const [isAdding, setIsAdding] = useState(false);

  function add(request: ReceiptCreateRequest, file: File | null) {
    // One key per receipt, kept until it is saved.
    onChange([...receipts, { key: newIdempotencyKey(), request, file }]);
    setIsAdding(false);
  }

  function remove(key: string) {
    const kept: VisitReceipt[] = [];
    for (const receipt of receipts) {
      if (receipt.key !== key) {
        kept.push(receipt);
      }
    }
    onChange(kept);
  }

  let form = null;
  let addButton = null;
  if (isAdding) {
    form = (
      <ReceiptForm
        protectedFieldsEnabled={protectedFieldsEnabled}
        clientOptions={[]}
        linkedToVisit
        embedded
        submitLabel="Lisää kuitti käynnille"
        isSaving={disabled}
        saveError={null}
        onSave={add}
        onCancel={() => setIsAdding(false)}
      />
    );
  } else {
    addButton = (
      <Button type="button" variant="secondary" icon={Plus} disabled={disabled} onClick={() => setIsAdding(true)}>
        Lisää kuitti
      </Button>
    );
  }

  let list = null;
  if (receipts.length > 0) {
    list = (
      <ul className="receipts__list" aria-label="Käynnin kuitit">
        {receipts.map((receipt, index) => (
          <li key={receipt.key} className="receipts__row">
            <span className="receipts__row-text">{formatDay(receipt.request.expense_date)}</span>
            <span className="receipts__row-amount">{formatEuros(receipt.request.amount)}</span>
            {receipt.file ? <Paperclip className="receipts__clip" aria-label="Kuva liitetty" /> : null}
            <button
              type="button"
              className="receipt-form__remove"
              disabled={disabled}
              aria-label={`Poista kuitti ${index + 1}`}
              onClick={() => remove(receipt.key)}
            >
              <X aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
    );
  }

  return (
    <div className="visit-receipts">
      <h3 className="visit-subheading">Kuitit</h3>
      {list}
      {form}
      {addButton}
    </div>
  );
}
