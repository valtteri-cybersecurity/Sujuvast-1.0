import type { FieldErrors, ManualCompletionDraft, VisitOptions } from '../../../types/visit';
import { manualFieldIds } from '../manualRules';
import { PriceField } from './PriceField';
import { SelectField } from './SelectField';

interface ManualVisitFieldsProps {
  options: VisitOptions;
  draft: ManualCompletionDraft;
  /** The latest day that can be chosen, YYYY-MM-DD. */
  maxDate: string;
  errors: FieldErrors;
  onClient: (clientId: string) => void;
  onService: (serviceId: string) => void;
  onPrice: (price: string) => void;
  onDate: (date: string) => void;
}

/** The client, the service with its price and the day of a visit entered by hand. One service per visit. */
export function ManualVisitFields({
  options,
  draft,
  maxDate,
  errors,
  onClient,
  onService,
  onPrice,
  onDate,
}: ManualVisitFieldsProps) {
  let priceField = null;
  if (draft.serviceId) {
    priceField = <PriceField value={draft.price} error={errors[manualFieldIds.price]} onChange={onPrice} />;
  }

  const dateError = errors[manualFieldIds.date];
  let dateDescribedBy: string | undefined;
  let dateErrorMessage = null;
  if (dateError) {
    dateDescribedBy = `${manualFieldIds.date}-error`;
    dateErrorMessage = (
      <p className="form-field__error" id={dateDescribedBy} role="alert">
        {dateError}
      </p>
    );
  }

  return (
    <div className="visit-manual">
      <SelectField
        id={manualFieldIds.clientId}
        label="Asiakas"
        placeholder="Valitse asiakas"
        value={draft.clientId}
        options={options.clients}
        error={errors[manualFieldIds.clientId]}
        onChange={onClient}
      />
      <div className="visit-form__service">
        <SelectField
          id={manualFieldIds.serviceId}
          label="Palvelu"
          placeholder="Valitse palvelu"
          value={draft.serviceId}
          options={options.services}
          error={errors[manualFieldIds.serviceId]}
          onChange={onService}
        />
        {priceField}
      </div>
      <div className="form-field visit-manual__date">
        <label className="form-field__label" htmlFor={manualFieldIds.date}>
          Päivämäärä
        </label>
        <input
          id={manualFieldIds.date}
          className="visit-control visit-date__input"
          type="date"
          min="1900-01-01"
          max={maxDate}
          value={draft.date}
          aria-invalid={Boolean(dateError)}
          aria-describedby={dateDescribedBy}
          onChange={(event) => onDate(event.target.value)}
        />
        {dateErrorMessage}
      </div>
    </div>
  );
}
