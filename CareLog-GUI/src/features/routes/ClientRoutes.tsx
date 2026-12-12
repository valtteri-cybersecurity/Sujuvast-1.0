import type { MouseEvent, ReactNode } from 'react';
import { Copy, Pencil, Route, Trash2, UserRound } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import type { SavedRoute } from '../../types/visit';
import { DetailHeader } from '../directory/DetailHeader';
import { RouteActions, RouteBody } from './RouteDetail';
import { destinationCount, routeChain, routePath, routeTotal } from './routeRegisterRules';
import type { RouteClient } from './routeGateway';

interface ClientRoutesProps {
  client: RouteClient;
  /** The routes of the client, the home visit first. */
  routes: SavedRoute[];
  /** The route whose details are shown below the list, or null. */
  selected: SavedRoute | null;
  /** A wide screen lists the routes as a table, a narrower one as rows. */
  isWide: boolean;
  exampleDistances: boolean;
  back: { to: string; label: string } | null;
  message: ReactNode;
  isBusy: boolean;
  onEdit: (route: SavedRoute) => void;
  onCopy: (route: SavedRoute) => void;
  onDelete: (route: SavedRoute) => void;
}

/** Keeps a click on a control inside a row from also opening the row. */
function stopRowClick(event: MouseEvent) {
  event.stopPropagation();
}

interface RowProps {
  routes: SavedRoute[];
  selectedId: string;
  isBusy: boolean;
  onEdit: (route: SavedRoute) => void;
  onCopy: (route: SavedRoute) => void;
  onDelete: (route: SavedRoute) => void;
}

/** The routes of a client as a table: name, places, number of places, length and actions. */
function RouteTable({ routes, selectedId, isBusy, onEdit, onCopy, onDelete }: RowProps) {
  const navigate = useNavigate();
  return (
    <div className="directory-table__scroll">
      <table className="directory-table routes-table" aria-label="Asiakkaan reitit">
        <thead>
          <tr>
            <th scope="col">Reitin nimi</th>
            <th scope="col">Kulku</th>
            <th scope="col">Kohteita</th>
            <th scope="col">Pituus</th>
            <th scope="col">Toiminnot</th>
          </tr>
        </thead>
        <tbody>
          {routes.map((route) => {
            const classes = ['directory-table__row'];
            let current: 'true' | undefined;
            if (route.id === selectedId) {
              classes.push('routes-table__row--selected');
              current = 'true';
            }
            let deleteButton = <span className="routes-icon-button routes-icon-button--empty" aria-hidden="true" />;
            if (!route.isDefault) {
              deleteButton = (
                <button
                  type="button"
                  className="routes-icon-button"
                  aria-label={`Poista: ${route.name}`}
                  title="Poista"
                  disabled={isBusy}
                  onClick={() => onDelete(route)}
                >
                  <Trash2 aria-hidden="true" />
                </button>
              );
            }
            return (
              <tr className={classes.join(' ')} key={route.id} onClick={() => navigate(routePath(route.id))}>
                <th scope="row">
                  <Link className="directory-table__name" to={routePath(route.id)} aria-current={current} onClick={stopRowClick}>
                    <Route aria-hidden="true" />
                    <span>{route.name}</span>
                  </Link>
                </th>
                <td className="routes-table__chain">
                  <span>{routeChain(route.legs)}</span>
                </td>
                <td className="routes-table__number">{destinationCount(route.legs)}</td>
                <td className="directory-table__price">{keepUnitWithNumber(routeTotal(route))}</td>
                <td onClick={stopRowClick}>
                  <div className="routes-table__actions">
                    <button
                      type="button"
                      className="routes-icon-button"
                      aria-label={`Muokkaa: ${route.name}`}
                      title="Muokkaa"
                      disabled={isBusy}
                      onClick={() => onEdit(route)}
                    >
                      <Pencil aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="routes-icon-button"
                      aria-label={`Kopioi: ${route.name}`}
                      title="Kopioi"
                      disabled={isBusy}
                      onClick={() => onCopy(route)}
                    >
                      <Copy aria-hidden="true" />
                    </button>
                    {deleteButton}
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** The routes of a client as rows that open each route. */
function RouteRows({ routes, selectedId }: { routes: SavedRoute[]; selectedId: string }) {
  return (
    <nav aria-label="Asiakkaan reitit">
      <ul className="directory-list__rows routes-rows">
        {routes.map((route) => {
          const classes = ['directory-list__row', 'routes-list__row'];
          let current: 'page' | undefined;
          if (route.id === selectedId) {
            classes.push('directory-list__row--selected');
            current = 'page';
          }
          return (
            <li key={route.id}>
              <Link className={classes.join(' ')} to={routePath(route.id)} aria-current={current}>
                <Route className="directory-list__icon" aria-hidden="true" />
                <span className="directory-list__title routes-list__text">
                  <span>{route.name}</span>
                  <span className="routes-list__subtitle">{routeChain(route.legs)}</span>
                </span>
                <span className="directory-list__detail routes-list__detail">{routeTotal(route)}</span>
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/** A length that may take two rows, such as vähintään 4,5 km, never parts the number and the unit. */
function keepUnitWithNumber(total: string): string {
  if (total.endsWith(' km')) {
    return `${total.slice(0, -3)}\u00a0km`;
  }
  return total;
}

/** The routes of one client and the details of the chosen route below them. */
export function ClientRoutes({
  client,
  routes,
  selected,
  isWide,
  exampleDistances,
  back,
  message,
  isBusy,
  onEdit,
  onCopy,
  onDelete,
}: ClientRoutesProps) {
  let selectedId = '';
  if (selected) {
    selectedId = selected.id;
  }

  let list;
  if (isWide) {
    list = (
      <RouteTable
        routes={routes}
        selectedId={selectedId}
        isBusy={isBusy}
        onEdit={onEdit}
        onCopy={onCopy}
        onDelete={onDelete}
      />
    );
  } else {
    list = <RouteRows routes={routes} selectedId={selectedId} />;
  }

  let details = null;
  if (selected) {
    const route = selected;
    details = (
      <section className="routes-selected" aria-labelledby="routes-selected-title">
        <div className="routes-selected__header">
          <h3 className="routes-selected__title" id="routes-selected-title">
            {route.name}
          </h3>
          <div className="directory-detail__actions">
            <RouteActions
              route={route}
              isBusy={isBusy}
              onEdit={() => onEdit(route)}
              onCopy={() => onCopy(route)}
              onDelete={() => onDelete(route)}
            />
          </div>
        </div>
        <RouteBody route={route} clientName={client.name} exampleDistances={exampleDistances} idPrefix="client-route" />
      </section>
    );
  }

  return (
    <article className="directory-detail" aria-label={client.name}>
      <DetailHeader icon={UserRound} title={client.name} back={back} />
      {message}
      {list}
      {details}
    </article>
  );
}
