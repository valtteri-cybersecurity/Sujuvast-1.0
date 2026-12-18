import { Plus, Trash2 } from 'lucide-react';
import type { ExtraCostDraft } from '../../../types/visit';
import { createExtraCost } from '../manualRules';

interface ExtraCostsEditorProps {
  costs: ExtraCostDraft[];
  onChange: (costs: ExtraCostDraft[]) => void;
}

/** Extra costs of a visit as rows of an amount and a description. There is no storage for them yet. */
export function ExtraCostsEditor({ costs, onChange }: ExtraCostsEditorProps) {
  function changeCost(key: number, part: 'amount' | 'description', value: string) {
    const changed: ExtraCostDraft[] = [];
    for (const cost of costs) {
      if (cost.key === key) {
        changed.push({ ...cost, [part]: value });
      } else {
        changed.push(cost);
      }
    }
    onChange(changed);
  }

  function removeCost(key: number) {
    const remaining: ExtraCostDraft[] = [];
    for (const cost of costs) {
      if (cost.key !== key) {
        remaining.push(cost);
      }
    }
    onChange(remaining);
  }

  return (
    <div className="visit-costs">
      <h3 className="visit-subheading">Lisäkulut</h3>
      <p className="visit-mode-note">Lisäkuluja ei vielä tallenneta.</p>
      <ol className="visit-costs__list">
        {costs.map((cost, index) => {
          const number = index + 1;
          const amountId = `extra-cost-${cost.key}-amount`;
          const descriptionId = `extra-cost-${cost.key}-description`;
          return (
            <li className="visit-costs__row" key={cost.key}>
              <label className="sr-only" htmlFor={amountId}>
                Lisäkulu {number}: summa euroina
              </label>
              <input
                id={amountId}
                className="visit-control"
                type="text"
                inputMode="decimal"
                autoComplete="off"
                maxLength={12}
                placeholder="€"
                value={cost.amount}
                onChange={(event) => changeCost(cost.key, 'amount', event.target.value)}
              />
              <label className="sr-only" htmlFor={descriptionId}>
                Lisäkulu {number}: kuvaus
              </label>
              <input
                id={descriptionId}
                className="visit-control"
                type="text"
                autoComplete="off"
                maxLength={255}
                placeholder="Kuvaus"
                value={cost.description}
                onChange={(event) => changeCost(cost.key, 'description', event.target.value)}
              />
              <button
                type="button"
                className="visit-legs__remove"
                aria-label={`Poista lisäkulu ${number}`}
                title={`Poista lisäkulu ${number}`}
                onClick={() => removeCost(cost.key)}
              >
                <Trash2 aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ol>
      <button type="button" className="visit-legs__add" onClick={() => onChange([...costs, createExtraCost()])}>
        <Plus aria-hidden="true" />
        Lisää kulu
      </button>
    </div>
  );
}

