import { CalendarDays } from 'lucide-react';
import type { SummaryCardData } from '../types/home';
import { Card } from './Card';

interface SummaryCardProps {
  data: SummaryCardData;
}

export function SummaryCard({ data }: SummaryCardProps) {
  const titleId = `${data.id}-summary-title`;
  let subtitle = null;
  if (data.subtitle) {
    subtitle = <p className="summary-card__subtitle">{data.subtitle}</p>;
  }

  return (
    <Card className="summary-card" labelledBy={titleId} padded>
      <div className="summary-card__header">
        <CalendarDays aria-hidden="true" />
        <div>
          <h2 id={titleId}>{data.title}</h2>
          {subtitle}
        </div>
      </div>
      <dl className="summary-card__metrics">
        {data.metrics.map((metric) => {
          const MetricIcon = metric.icon;
          return (
            <div className="summary-card__metric" key={metric.id}>
              <dt>
                <MetricIcon aria-hidden="true" />
                <span>{metric.label}</span>
              </dt>
              <dd>{metric.value}</dd>
            </div>
          );
        })}
      </dl>
    </Card>
  );
}
