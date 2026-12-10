import type { ReactNode } from 'react';
import { Copy, Info, ListOrdered, Pencil, Route, Trash2 } from 'lucide-react';
import { Button } from '../../components/Button';
import { InfoList } from '../../components/InfoList';
import type { SavedRoute } from '../../types/visit';
import { DetailHeader } from '../directory/DetailHeader';
import { DetailSection } from '../directory/DetailSection';
import { placesOf } from '../visits/routeRules';
import { legKm, routeTotal } from './routeRegisterRules';

interface RouteActionsProps {
  route: SavedRoute;
  isBusy: boolean;
  onEdit: () => void;
  onCopy: () => void;
  onDelete: () => void;
}

/** Muokkaa, Kopioi and Poista of one route. The home visit of a client cannot be deleted. */
export function RouteActions({ route, isBusy, onEdit, onCopy, onDelete }: RouteActionsProps) {
  let deleteButton = null;
  if (!route.isDefault) {
    deleteButton = (
      <Button variant="secondary" icon={Trash2} onClick={onDelete} disabled={isBusy}>
        Poista
      </Button>
    );
  }
  return (
    <>
      <Button variant="brand" icon={Pencil} onClick={onEdit} disabled={isBusy}>
        Muokkaa
      </Button>
      <Button variant="secondary" icon={Copy} onClick={onCopy} disabled={isBusy}>
        Kopioi
      </Button>
      {deleteButton}
    </>
  );
}

function stopRole(index: number, places: string[]): string {
  const last = places.length - 1;
  if (index === 0) {
    return 'lähtö';
  }
  if (index === last && places[last] === places[0]) {
    return 'paluu';
  }
  if (index === last) {
    return 'määränpää';
  }
  return '';
}

interface RouteBodyProps {
  route: SavedRoute;
  /** The name of the client of a client route, or empty. */
  clientName: string;
  /** True when the distances are examples, not a map service's. */
  exampleDistances: boolean;
  /** Starts the ids of the section titles. */
  idPrefix: string;
}

/**
 * The details of a route: its name, client and length, and its places in order with the
 * kilometres of the leg that leads to each.
 */
export function RouteBody({ route, clientName, exampleDistances, idPrefix }: RouteBodyProps) {
  const places = placesOf(route.legs);
  let example = null;
  if (exampleDistances) {
    example = <span className="routes-example">esimerkkietäisyys</span>;
  }
  const rows = [{ label: 'Reitin nimi', value: route.name }];
  if (clientName) {
    rows.push({ label: 'Asiakas', value: clientName });
  }
  if (route.description) {
    rows.push({ label: 'Kuvaus', value: route.description });
  }
  rows.push({ label: 'Pituus', value: routeTotal(route) });

  return (
    <div className="directory-detail__grid routes-body">
      <DetailSection id={`${idPrefix}-basic-title`} title="Perustiedot" icon={Info}>
        <InfoList rows={rows} />
      </DetailSection>
      <DetailSection id={`${idPrefix}-stops-title`} title="Reitin kohteet (järjestyksessä)" icon={ListOrdered}>
        <ol className="routes-stops">
          {places.map((place, index) => {
            const role = stopRole(index, places);
            let roleText = null;
            if (role) {
              roleText = <span className="routes-stops__role">({role})</span>;
            }
            let km = null;
            if (index > 0) {
              km = <span className="routes-stops__km">{legKm(route.legs[index - 1].distanceKm)}</span>;
            }
            return (
              <li className="routes-stops__row" key={`${index}-${place}`}>
                <span className="routes-stops__number" aria-hidden="true">
                  {index + 1}
                </span>
                <span className="routes-stops__place">
                  {place} {roleText}
                </span>
                {km}
              </li>
            );
          })}
        </ol>
        <p className="routes-stops__total">
          <span>Yhteensä</span> <strong>{routeTotal(route)}</strong> {example}
        </p>
      </DetailSection>
    </div>
  );
}

interface RouteDetailProps {
  route: SavedRoute;
  clientName: string;
  exampleDistances: boolean;
  back: { to: string; label: string } | null;
  message: ReactNode;
  isBusy: boolean;
  onEdit: () => void;
  onCopy: () => void;
  onDelete: () => void;
}

/** One route as a page of its own: an own route, or a client route on a compact screen. */
export function RouteDetail({
  route,
  clientName,
  exampleDistances,
  back,
  message,
  isBusy,
  onEdit,
  onCopy,
  onDelete,
}: RouteDetailProps) {
  const actions = <RouteActions route={route} isBusy={isBusy} onEdit={onEdit} onCopy={onCopy} onDelete={onDelete} />;
  return (
    <article className="directory-detail" aria-label={route.name}>
      <DetailHeader icon={Route} title={route.name} back={back} actions={actions} />
      {message}
      <RouteBody route={route} clientName={clientName} exampleDistances={exampleDistances} idPrefix="route" />
    </article>
  );
}
