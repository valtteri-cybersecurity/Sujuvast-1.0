import { useCallback } from 'react';
import { useOutletContext } from 'react-router-dom';
import { Button } from '../../components/Button';
import { LilyDecoration } from '../../components/LilyDecoration';
import { PageContainer } from '../../components/PageContainer';
import { StatusBanner } from '../../components/StatusBanner';
import { SummaryCard } from '../../components/SummaryCard';
import { useCompactLayout } from '../../hooks/useCompactLayout';
import type { LayoutOutletContext } from '../../types/navigation';
import { LOAD_ERROR_MESSAGE } from '../directory/directoryRules';
import { useLoadedData } from '../directory/useLoadedData';
import type { HomeGateway } from './homeGateway';
import { PrimaryActionButtons } from './PrimaryActionButtons';
import { SummarySection } from './SummarySection';
import { UpcomingVisitsSection } from './UpcomingVisitsSection';
import { WelcomeSection } from './WelcomeSection';

interface HomePageProps {
  gateway: HomeGateway;
}

export function HomePage({ gateway }: HomePageProps) {
  const { notify } = useOutletContext<LayoutOutletContext>();
  const isCompact = useCompactLayout();
  const load = useCallback(() => gateway.load(), [gateway]);
  const { data, failed, refresh } = useLoadedData(load);
  // The compact layout offers these actions in the bottom navigation instead.
  let primaryActions = null;
  if (!isCompact) {
    primaryActions = <PrimaryActionButtons onNotify={notify} />;
  }

  // A failed load shows an error and never example figures.
  let content = <StatusBanner variant="loading" message="Ladataan tietoja…" />;
  if (data) {
    content = (
      <>
        <div className="home-page__daily-summaries">
          {data.summaryCards.map((summary) => (
            <SummaryCard data={summary} key={summary.id} />
          ))}
        </div>
        <div className="home-page__details">
          <UpcomingVisitsSection upcomingVisits={data.upcomingVisits} />
          <SummarySection weeklyMetrics={data.weeklyMetrics} />
        </div>
      </>
    );
  } else if (failed) {
    content = (
      <div className="directory-load-error">
        <StatusBanner variant="error" message={LOAD_ERROR_MESSAGE} />
        <Button variant="secondary" onClick={() => refresh()}>
          Yritä uudelleen
        </Button>
      </div>
    );
  }

  return (
    <PageContainer>
      <div className="home-page">
        <WelcomeSection />
        {primaryActions}
        {content}
        <div className="home-page__bottom-decorations" aria-hidden="true">
          <LilyDecoration variant="mobile-bottom-left" className="home-page__bottom-lily home-page__bottom-lily--left" />
          <GoldBottomFlourish />
          <LilyDecoration variant="mobile-bottom-right" className="home-page__bottom-lily home-page__bottom-lily--right" />
        </div>
      </div>
    </PageContainer>
  );
}

function GoldBottomFlourish() {
  return (
    <svg viewBox="0 0 300 35" fill="none" aria-hidden="true" focusable="false">
      <path d="M3 8C49 37 97 1 146 17C194 34 244 1 297 10" stroke="#E8B82D" strokeWidth="2.5" strokeLinecap="round" />
    </svg>
  );
}
