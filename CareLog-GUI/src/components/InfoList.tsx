import type { ReactNode } from 'react';

export interface InfoRow {
  label: string;
  /** An empty value is shown as a dash. */
  value: ReactNode;
}

interface InfoListProps {
  rows: InfoRow[];
}

/** Read-only details as label and value rows. */
export function InfoList({ rows }: InfoListProps) {
  return (
    <dl className="info-list">
      {rows.map((row) => {
        let value = row.value;
        if (value === null || value === undefined || value === '') {
          value = '–';
        }
        return (
          <div className="info-list__row" key={row.label}>
            <dt>{row.label}</dt>
            <dd>{value}</dd>
          </div>
        );
      })}
    </dl>
  );
}
