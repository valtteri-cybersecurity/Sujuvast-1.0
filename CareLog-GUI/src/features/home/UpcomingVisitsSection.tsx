import { CalendarDays, ChevronRight } from 'lucide-react';
import { Card } from '../../components/Card';
import type { UpcomingVisit } from '../../types/home';

interface UpcomingVisitsSectionProps {
  upcomingVisits: UpcomingVisit[];
}

export function UpcomingVisitsSection({ upcomingVisits }: UpcomingVisitsSectionProps) {
  let list = <p className="upcoming-visits__empty">Ei tulevia käyntejä.</p>;
  if (upcomingVisits.length > 0) {
    list = (
      <ul className="upcoming-visits__list">
        {upcomingVisits.map((visit) => (
          <li className="upcoming-visits__item" key={visit.id}>
            <span className="upcoming-visits__icon" aria-hidden="true">
              <CalendarDays />
            </span>
            <p>
              <strong>{visit.time}</strong>
              <span>{visit.description} – {visit.customerName}</span>
            </p>
            <ChevronRight className="upcoming-visits__chevron" aria-hidden="true" />
          </li>
        ))}
      </ul>
    );
  }

  return (
    <Card className="upcoming-visits" labelledBy="upcoming-visits-title">
      <div className="section-card-header">
        <CalendarDays aria-hidden="true" />
        <h2 id="upcoming-visits-title">Tulevat käynnit</h2>
      </div>
      {list}
    </Card>
  );
}
