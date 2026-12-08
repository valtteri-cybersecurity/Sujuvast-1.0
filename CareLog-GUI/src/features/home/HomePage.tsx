import { useOutletContext } from 'react-router-dom';
import { LilyDecoration } from '../../components/LilyDecoration';
import { SummaryCard } from '../../components/SummaryCard';
import { summaryCards } from '../../mocks/homeData';
import type { LayoutOutletContext } from '../../types/navigation';
import { PrimaryActionButtons } from './PrimaryActionButtons';
import { SummarySection } from './SummarySection';
import { UpcomingVisitsSection } from './UpcomingVisitsSection';
import { WelcomeSection } from './WelcomeSection';

export function HomePage() {
  const { notify } = useOutletContext<LayoutOutletContext>();

  return (
    <div className="home-page">
      <WelcomeSection />
      <PrimaryActionButtons onNotify={notify} />
      <div className="home-page__daily-summaries">
        {summaryCards.map((summary) => (
          <SummaryCard data={summary} key={summary.id} />
        ))}
      </div>
      <div className="home-page__details">
        <UpcomingVisitsSection />
        <SummarySection />
      </div>
      <div className="home-page__bottom-decorations" aria-hidden="true">
        <LilyDecoration variant="mobile-bottom-left" className="home-page__bottom-lily home-page__bottom-lily--left" />
        <GoldBottomFlourish />
        <LilyDecoration variant="mobile-bottom-right" className="home-page__bottom-lily home-page__bottom-lily--right" />
      </div>
    </div>
  );
}

function GoldBottomFlourish() {
  return (
    <svg viewBox="0 0 300 35" fill="none" aria-hidden="true" focusable="false">
      <path d="M3 8C49 37 97 1 146 17C194 34 244 1 297 10" stroke="#E8B82D" strokeWidth="2.5" strokeLinecap="round" />
    </svg>
  );
}
