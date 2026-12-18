import type { ReactNode } from 'react';
import { Layers3, Pencil, Route, UserRound } from 'lucide-react';
import { Button } from '../../components/Button';
import { InfoList } from '../../components/InfoList';
import type { InfoRow } from '../../components/InfoList';
import type { ClientRecord } from '../../types/client';
import type { ServiceRecord } from '../../types/service';
import type { SavedRoute } from '../../types/visit';
import { ArchivePanel, MoreButton } from '../directory/ArchiveControls';
import { DetailHeader } from '../directory/DetailHeader';
import { DetailSection } from '../directory/DetailSection';
import { TabPanel, Tabs } from '../directory/Tabs';
import type { TabItem } from '../directory/Tabs';
import { formatHourlyRate } from '../services/serviceRules';
import { describeTotal, placesOf, routeTitle, totalOfSavedLegs } from '../visits/routeRules';
import { clientAddress, clientName, defaultServiceId, linkedServices } from './clientRules';

const MORE_PANEL_ID = 'client-more-panel';
const TAB_PREFIX = 'client';

export type ClientTab = 'basic' | 'services';

const clientTabs: TabItem[] = [
  { id: 'basic', label: 'Perustiedot', icon: UserRound },
  { id: 'services', label: 'Palveluasetukset', icon: Layers3 },
];

interface ClientDetailProps {
  client: ClientRecord;
  services: ServiceRecord[];
  /** Null while the routes are loading or when they could not be loaded. */
  routes: SavedRoute[] | null;
  back: { to: string; label: string } | null;
  message: ReactNode;
  isMoreOpen: boolean;
  isBusy: boolean;
  tab: ClientTab;
  onTabChange: (tab: ClientTab) => void;
  onEdit: () => void;
  onToggleMore: () => void;
  onArchive: () => void;
  onRestore: () => void;
  /** False while the record cannot be archived and restored: no archive actions are shown. */
  canArchive?: boolean;
}

/** A phone number as a link, so that a phone can call it. */
function phoneLink(phone: string | null): ReactNode {
  if (!phone) {
    return null;
  }
  let digits = '';
  for (const character of phone) {
    if (character === '+' || (character >= '0' && character <= '9')) {
      digits += character;
    }
  }
  return (
    <a className="info-list__phone" href={`tel:${digits}`}>
      {phone}
    </a>
  );
}

function serviceRows(client: ClientRecord, services: ServiceRecord[]) {
  const linked = linkedServices(client, services);
  if (linked.length === 0) {
    return <p className="directory-section__empty">Ei liitettyjä palveluita.</p>;
  }
  const defaultId = defaultServiceId(client, services);
  return (
    <ul className="directory-items">
      {linked.map((service) => {
        let note = '';
        if (service.archived) {
          note = 'arkistoitu';
        } else if (service.id === defaultId) {
          note = 'oletus';
        }
        let noteElement = null;
        if (note) {
          noteElement = <span className="directory-items__note">{note}</span>;
        }
        return (
          <li key={service.id} className="directory-items__row">
            <span className="directory-items__title">
              {service.name}
              {noteElement}
            </span>
            <span className="directory-items__value">{formatHourlyRate(service.defaultHourlyRate)}</span>
          </li>
        );
      })}
    </ul>
  );
}

/** The default service of the client and its hourly price, as the visit views fill them in. */
function defaultServiceRows(client: ClientRecord, services: ServiceRecord[]): InfoRow[] {
  const defaultId = defaultServiceId(client, services);
  let name = '';
  let price = '';
  for (const service of services) {
    if (service.id === defaultId) {
      name = service.name;
      price = formatHourlyRate(service.defaultHourlyRate);
    }
  }
  return [
    { label: 'Oletuspalvelu', value: name },
    { label: 'Tuntihinta', value: price },
  ];
}

function routeRows(routes: SavedRoute[] | null) {
  if (routes === null) {
    return <p className="directory-section__empty">Ladataan…</p>;
  }
  if (routes.length === 0) {
    return <p className="directory-section__empty">Ei tallennettuja reittejä.</p>;
  }
  return (
    <ul className="directory-items">
      {routes.map((route) => (
        <li key={route.id} className="directory-items__row directory-items__row--stacked">
          <span className="directory-items__title">{routeTitle(route)}</span>
          <span className="directory-items__detail">
            {placesOf(route.legs).join(' → ')} · {describeTotal(totalOfSavedLegs(route.legs))}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** The details of one client: contact details and address, linked services and saved routes. */
export function ClientDetail({
  client,
  services,
  routes,
  back,
  message,
  isMoreOpen,
  isBusy,
  tab,
  onTabChange,
  onEdit,
  onToggleMore,
  onArchive,
  onRestore,
  canArchive = true,
}: ClientDetailProps) {
  function selectTab(id: string) {
    if (id === 'services') {
      onTabChange('services');
    } else {
      onTabChange('basic');
    }
  }

  let panel = null;
  if (isMoreOpen && canArchive) {
    panel = (
      <ArchivePanel
        id={MORE_PANEL_ID}
        archived={client.archived}
        archiveLabel="Arkistoi asiakas"
        isBusy={isBusy}
        onArchive={onArchive}
        onRestore={onRestore}
      />
    );
  }

  let moreButton = null;
  if (canArchive) {
    moreButton = <MoreButton controls={MORE_PANEL_ID} isExpanded={isMoreOpen} onToggle={onToggleMore} />;
  }
  const actions = (
    <>
      <Button variant="brand" icon={Pencil} onClick={onEdit}>
        Muokkaa
      </Button>
      {moreButton}
    </>
  );

  return (
    <article className="directory-detail" aria-label={clientName(client)}>
      <DetailHeader icon={UserRound} title={clientName(client)} archived={client.archived} back={back} actions={actions}>
        {panel}
      </DetailHeader>
      {message}
      <Tabs idPrefix={TAB_PREFIX} label="Asiakkaan välilehdet" tabs={clientTabs} selectedId={tab} onSelect={selectTab} />
      <TabPanel idPrefix={TAB_PREFIX} id="basic" selectedId={tab}>
        <div className="directory-detail__grid">
          <DetailSection id="client-contact-title" title="Asiakkaan tiedot" icon={UserRound}>
            <InfoList
              rows={[
                { label: 'Puhelin', value: phoneLink(client.phone) },
                { label: 'Sähköposti', value: client.email },
                { label: 'Osoite', value: clientAddress(client) },
              ]}
            />
          </DetailSection>
          <DetailSection id="client-settings-title" title="Palveluasetukset" icon={Layers3}>
            <InfoList rows={defaultServiceRows(client, services)} />
          </DetailSection>
        </div>
      </TabPanel>
      <TabPanel idPrefix={TAB_PREFIX} id="services" selectedId={tab}>
        <div className="directory-detail__grid">
          <DetailSection id="client-services-title" title="Palvelut" icon={Layers3}>
            {serviceRows(client, services)}
          </DetailSection>
          <DetailSection id="client-routes-title" title="Tallennetut reitit" icon={Route}>
            {routeRows(routes)}
          </DetailSection>
        </div>
      </TabPanel>
    </article>
  );
}
