import { BarChart3 } from 'lucide-react';
import { Card } from '../../components/Card';
import type { WeeklyMetric } from '../../types/home';

interface SummarySectionProps {
  weeklyMetrics: WeeklyMetric[];
}

export function SummarySection({ weeklyMetrics }: SummarySectionProps) {
  return (
    <Card className="weekly-summary" labelledBy="weekly-summary-title">
      <div className="section-card-header">
        <BarChart3 aria-hidden="true" />
        <h2 id="weekly-summary-title">Viikon yhteenveto</h2>
      </div>
      <dl className="weekly-summary__metrics">
        {weeklyMetrics.map((metric) => {
          const classes = ['weekly-summary__metric'];
          const MetricIcon = metric.icon;
          if (metric.id === 'financial-result') {
            classes.push('weekly-summary__metric--result');
          }

          return (
            <div className={classes.join(' ')} key={metric.id}>
              <dt>
                {MetricIcon && <MetricIcon aria-hidden="true" />}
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
