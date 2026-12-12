import { Fragment } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import { Layers3, Pencil } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import type { ServiceRecord } from '../../types/service';
import { ArchivePanel, MoreButton } from '../directory/ArchiveControls';
import { DirectoryTools } from '../directory/DirectoryList';
import type { DirectoryFilter } from '../directory/directoryRules';
import { formatHourlyRate } from './serviceRules';

interface ServiceTableProps {
  services: ServiceRecord[];
  emptyText: string;
  query: string;
  filter: DirectoryFilter;
  message: ReactNode;
  /** The id of the service whose additional options are open. */
  moreOpenFor: number | null;
  isBusy: boolean;
  pathOf: (serviceId: number) => string;
  onNew: () => void;
  onQueryChange: (query: string) => void;
  onFilterChange: (filter: DirectoryFilter) => void;
  onOpen: (serviceId: number) => void;
  onEdit: (serviceId: number) => void;
  onToggleMore: (serviceId: number) => void;
  onArchive: (serviceId: number) => void;
  onRestore: (serviceId: number) => void;
  /** False while services cannot be archived: no archive actions are shown. */
  canArchive?: boolean;
}

/** Keeps a click on a control inside a row from also opening the row. */
function stopRowClick(event: MouseEvent) {
  event.stopPropagation();
}

/** The services of a wide screen as a table: name, description, hourly price and actions. */
export function ServiceTable({
  services,
  emptyText,
  query,
  filter,
  message,
  moreOpenFor,
  isBusy,
  pathOf,
  onNew,
  onQueryChange,
  onFilterChange,
  onOpen,
  onEdit,
  onToggleMore,
  onArchive,
  onRestore,
  canArchive = true,
}: ServiceTableProps) {
  let rows: ReactNode = (
    <tr>
      <td colSpan={4} className="directory-table__empty">
        {emptyText}
      </td>
    </tr>
  );
  if (services.length > 0) {
    rows = services.map((service) => {
      const panelId = `service-more-${service.id}`;
      const isOpen = moreOpenFor === service.id;
      let panelRow = null;
      if (isOpen && canArchive) {
        panelRow = (
          <tr className="directory-table__panel-row">
            <td colSpan={4}>
              <ArchivePanel
                id={panelId}
                archived={service.archived}
                archiveLabel="Arkistoi palvelu"
                isBusy={isBusy}
                onArchive={() => onArchive(service.id)}
                onRestore={() => onRestore(service.id)}
              />
            </td>
          </tr>
        );
      }
      let moreButton = null;
      if (canArchive) {
        moreButton = (
          <MoreButton
            controls={panelId}
            isExpanded={isOpen}
            recordName={service.name}
            onToggle={() => onToggleMore(service.id)}
          />
        );
      }
      return (
        <Fragment key={service.id}>
          <tr className="directory-table__row" onClick={() => onOpen(service.id)}>
            <th scope="row">
              <Link className="directory-table__name" to={pathOf(service.id)} onClick={stopRowClick}>
                <Layers3 aria-hidden="true" />
                <span>{service.name}</span>
              </Link>
            </th>
            <td>
              <span className="directory-table__description">{service.description}</span>
            </td>
            <td className="directory-table__price">{formatHourlyRate(service.defaultHourlyRate)}</td>
            <td onClick={stopRowClick}>
              <div className="directory-table__actions">
                <Button
                  variant="secondary"
                  icon={Pencil}
                  aria-label={`Muokkaa: ${service.name}`}
                  onClick={() => onEdit(service.id)}
                >
                  Muokkaa
                </Button>
                {moreButton}
              </div>
            </td>
          </tr>
          {panelRow}
        </Fragment>
      );
    });
  }

  return (
    <Card as="div" className="directory-list directory-list--table">
      <DirectoryTools
        idPrefix="services"
        newLabel="Uusi palvelu"
        searchLabel="Hae palvelua"
        countLabel="Palveluita"
        count={services.length}
        query={query}
        filter={filter}
        onNew={onNew}
        onQueryChange={onQueryChange}
        onFilterChange={onFilterChange}
        hasArchive={canArchive}
      />
      {message}
      <div className="directory-table__scroll">
        <table className="directory-table" aria-label="Palvelut">
          <thead>
            <tr>
              <th scope="col">Palvelu</th>
              <th scope="col">Kuvaus</th>
              <th scope="col">Hinta</th>
              <th scope="col">Toiminnot</th>
            </tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </Card>
  );
}
