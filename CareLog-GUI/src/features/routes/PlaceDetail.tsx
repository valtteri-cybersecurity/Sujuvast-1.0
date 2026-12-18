import type { ReactNode } from 'react';
import { Info, MapPin, Pencil, Route, Trash2 } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Button } from '../../components/Button';
import { InfoList } from '../../components/InfoList';
import type { SavedPlace, SavedRoute } from '../../types/visit';
import { DetailHeader } from '../directory/DetailHeader';
import { DetailSection } from '../directory/DetailSection';
import { routeLabel, routePath } from './routeRegisterRules';
import type { RouteClient } from './routeGateway';

interface PlaceDetailProps {
  place: SavedPlace;
  /** The client of the place, or null for a place of every client. */
  client: RouteClient | null;
  /** The saved routes that pass the place. */
  usedBy: SavedRoute[];
  clients: RouteClient[];
  back: { to: string; label: string } | null;
  message: ReactNode;
  isBusy: boolean;
  onEdit: () => void;
  onDelete: () => void;
}

/** One errand place: its own name, official name, address, client and the routes that use it. */
export function PlaceDetail({ place, client, usedBy, clients, back, message, isBusy, onEdit, onDelete }: PlaceDetailProps) {
  let clientValue: ReactNode = 'Yleinen kohde';
  if (client) {
    clientValue = (
      <Link className="routes-chip routes-chip--link" to={`/asiakkaat/${client.id}`}>
        {client.name}
      </Link>
    );
  }

  let routes: ReactNode = <p className="directory-section__empty">Ei käytössä reiteillä.</p>;
  if (usedBy.length > 0) {
    routes = (
      <ul className="directory-items">
        {usedBy.map((route) => (
          <li key={route.id} className="directory-items__row">
            <Link className="directory-items__title" to={routePath(route.id)}>
              {routeLabel(route, clients)}
            </Link>
          </li>
        ))}
      </ul>
    );
  }

  const actions = (
    <>
      <Button variant="brand" icon={Pencil} onClick={onEdit} disabled={isBusy}>
        Muokkaa
      </Button>
      <Button variant="secondary" icon={Trash2} onClick={onDelete} disabled={isBusy}>
        Poista
      </Button>
    </>
  );

  return (
    <article className="directory-detail" aria-label={place.alias}>
      <DetailHeader icon={MapPin} title={place.alias} back={back} actions={actions} />
      {message}
      <div className="directory-detail__grid">
        <DetailSection id="place-basic-title" title="Perustiedot" icon={Info}>
          <InfoList
            rows={[
              { label: 'Oma nimi', value: place.alias },
              { label: 'Virallinen nimi', value: place.officialName },
              { label: 'Osoite', value: place.address },
              { label: 'Asiakas', value: clientValue },
            ]}
          />
        </DetailSection>
        <DetailSection id="place-routes-title" title="Reitit" icon={Route}>
          {routes}
        </DetailSection>
      </div>
    </article>
  );
}
