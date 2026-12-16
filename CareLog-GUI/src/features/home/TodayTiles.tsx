import type { SummaryCardData } from '../../types/home';

// The figures of today in the order of the laptop screen of the public home page.
const tiles = [
  { id: 'visits', label: 'Tämän päivän käynnit' },
  { id: 'distance', label: 'Ajetut kilometrit' },
  { id: 'financial-result', label: '' },
];

interface TodayTilesProps {
  today: SummaryCardData;
}

/** Today's visits, kilometres and result as three tiles. */
export function TodayTiles({ today }: TodayTilesProps) {
  const items = [];
  for (const tile of tiles) {
    const metric = today.metrics.find((candidate) => candidate.id === tile.id);
    if (!metric) {
      continue;
    }
    const Icon = metric.icon;
    let label = tile.label;
    if (!label) {
      label = metric.label;
    }
    items.push(
      <div className="today-tile" key={metric.id}>
        <dt>
          <span className="today-tile__icon" aria-hidden="true">
            <Icon />
          </span>
          {label}
        </dt>
        <dd>{metric.value}</dd>
      </div>,
    );
  }

  return (
    <section className="home-page__daily-summaries" aria-labelledby="today-tiles-title">
      <h2 id="today-tiles-title" className="sr-only">
        {today.title}
      </h2>
      <dl className="today-tiles">{items}</dl>
    </section>
  );
}
