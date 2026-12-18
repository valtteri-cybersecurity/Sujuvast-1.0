import { useCallback } from 'react';
import { Button } from '../../components/Button';
import { LilyDecoration } from '../../components/LilyDecoration';
import { PageContainer } from '../../components/PageContainer';
import { StatusBanner } from '../../components/StatusBanner';
import { LOAD_ERROR_MESSAGE } from '../directory/directoryRules';
import { useLoadedData } from '../directory/useLoadedData';
import type { HomeGateway } from './homeGateway';
import { SummarySection } from './SummarySection';
import { TodayTiles } from './TodayTiles';
import { UpcomingVisitsSection } from './UpcomingVisitsSection';
import { WelcomeSection } from './WelcomeSection';

interface HomePageProps {
  gateway: HomeGateway;
}

export function HomePage({ gateway }: HomePageProps) {
  const load = useCallback(() => gateway.load(), [gateway]);
  const { data, failed, refresh } = useLoadedData(load);
  // Luo käynti is in the sidebar right under Etusivu and in the bottom bar, not in the content.

  // A failed load shows an error and never example figures.
  let content = <StatusBanner variant="loading" message="Ladataan tietoja…" />;
  if (data) {
    // The compact layout hides the tiles and shows the welcome card and the upcoming visits at once.
    let todayTiles = null;
    const today = data.summaryCards.find((summary) => summary.id === 'today');
    if (today) {
      todayTiles = <TodayTiles today={today} />;
    }
    content = (
      <>
        {todayTiles}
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
