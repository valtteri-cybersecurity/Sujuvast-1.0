import type { ReactNode } from 'react';
import { Euro, Info, Layers3, Pencil } from 'lucide-react';
import { Button } from '../../components/Button';
import { InfoList } from '../../components/InfoList';
import type { ServiceRecord } from '../../types/service';
import { ArchivePanel, MoreButton } from '../directory/ArchiveControls';
import { DetailHeader } from '../directory/DetailHeader';
import { DetailSection } from '../directory/DetailSection';
import { formatHourlyRate } from './serviceRules';

const MORE_PANEL_ID = 'service-more-panel';

interface ServiceDetailProps {
  service: ServiceRecord;
  back: { to: string; label: string } | null;
  message: ReactNode;
  isMoreOpen: boolean;
  isBusy: boolean;
  onEdit: () => void;
  onToggleMore: () => void;
  onArchive: () => void;
  onRestore: () => void;
  /** False while the record cannot be archived and restored: no archive actions are shown. */
  canArchive?: boolean;
}

/** The details of one service: its name, description and hourly price. */
export function ServiceDetail({
  service,
  back,
  message,
  isMoreOpen,
  isBusy,
  onEdit,
  onToggleMore,
  onArchive,
  onRestore,
  canArchive = true,
}: ServiceDetailProps) {
  let panel = null;
  if (isMoreOpen && canArchive) {
    panel = (
      <ArchivePanel
        id={MORE_PANEL_ID}
        archived={service.archived}
        archiveLabel="Arkistoi palvelu"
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
    <article className="directory-detail" aria-label={service.name}>
      <DetailHeader icon={Layers3} title={service.name} archived={service.archived} back={back} actions={actions}>
        {panel}
      </DetailHeader>
      {message}
      <div className="directory-detail__grid">
        <DetailSection id="service-info-title" title="Palvelun tiedot" icon={Info}>
          <InfoList
            rows={[
              { label: 'Palvelun nimi', value: service.name },
              { label: 'Kuvaus', value: service.description },
            ]}
          />
        </DetailSection>
        <DetailSection id="service-price-title" title="Hinnoittelu" icon={Euro}>
          <InfoList rows={[{ label: 'Tuntihinta', value: formatHourlyRate(service.defaultHourlyRate) }]} />
        </DetailSection>
      </div>
    </article>
  );
}
