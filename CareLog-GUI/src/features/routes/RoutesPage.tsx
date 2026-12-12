import { useCallback, useEffect, useRef, useState } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import { MapPin, Route, UserRound, Users } from 'lucide-react';
import { useLocation, useNavigate, useOutletContext, useParams } from 'react-router-dom';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { PageContainer } from '../../components/PageContainer';
import { PageHeader } from '../../components/PageHeader';
import { StatusBanner } from '../../components/StatusBanner';
import { useCompactLayout } from '../../hooks/useCompactLayout';
import type { SavedPlace, SavedRoute, SavedRouteLeg } from '../../types/visit';
import { DirectoryLayout } from '../directory/DirectoryLayout';
import { LOAD_ERROR_MESSAGE, PREVIEW_SAVE_NOTICE, SAVE_ERROR_MESSAGE } from '../directory/directoryRules';
import { TabPanel, Tabs } from '../directory/Tabs';
import type { TabItem } from '../directory/Tabs';
import { useLoadedData } from '../directory/useLoadedData';
import { ClientRoutes } from './ClientRoutes';
import { ConfirmDelete } from './ConfirmDelete';
import { ConfirmLeave } from './ConfirmLeave';
import { PlaceDetail } from './PlaceDetail';
import { PlaceForm } from './PlaceForm';
import { RouteDetail } from './RouteDetail';
import { RouteForm } from './RouteForm';
import { RouteList } from './RouteList';
import { useRouteTableLayout } from './useRouteTableLayout';
import type { RouteListItem } from './RouteList';
import {
  ROUTES_BASE,
  clientPath,
  copyName,
  draftFromRoute,
  filterPlaces,
  filterRouteClients,
  filterRouteList,
  findPlace,
  findRoute,
  findRouteClient,
  newRouteDraft,
  newRoutePath,
  parseRoutesPath,
  placePath,
  routeCountText,
  routeLabel,
  routePath,
  routesOfClient,
  routeTotal,
  routesUsingPlace,
  tabPath,
} from './routeRegisterRules';
import type { RoutesTab } from './routeRegisterRules';
import type { PlaceRequest, RouteGateway, RouteRegisterData, RouteRequest } from './routeGateway';
import type { LayoutOutletContext } from '../../types/navigation';

const TAB_PREFIX = 'routes';

const routeTabs: TabItem[] = [
  { id: 'client', label: 'Asiakasreitit', icon: Users },
  { id: 'own', label: 'Omat reitit', icon: Route },
  { id: 'places', label: 'Asiointikohteet', icon: MapPin },
];

interface RoutesPageProps {
  gateway: RouteGateway;
}

/** A message that belongs to one address, so that it disappears when the user moves on. */
interface PageMessage {
  path: string;
  text: string;
  variant: 'info' | 'error';
}

/** What waits for a confirmation before it is deleted. */
interface PendingDelete {
  kind: 'route' | 'place';
  id: string;
}

interface Queries {
  client: string;
  own: string;
  places: string;
}

function emptyText(query: string, none: string, noMatch: string): string {
  if (query.trim()) {
    return noMatch;
  }
  return none;
}

/**
 * Reitit: the routes of the clients, the user's own routes and the saved errand places. Each tab
 * has its search and its add button; a wide screen shows the chosen record beside the list, a
 * compact screen one of them at a time. Only route templates are kept here, never driven trips.
 */
export function RoutesPage({ gateway }: RoutesPageProps) {
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const params = useParams();
  const isCompact = useCompactLayout();
  const isWide = useRouteTableLayout();
  const location = parseRoutesPath(params['*'], search);

  const load = useCallback(() => gateway.load(), [gateway]);
  const { data, failed, refresh } = useLoadedData(load);

  const [queries, setQueries] = useState<Queries>({ client: '', own: '', places: '' });
  const [message, setMessage] = useState<PageMessage | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const [pending, setPending] = useState<PendingDelete | null>(null);
  // An open form with changes asks before it is left; the way out waits for the answer.
  const [isFormDirty, setIsFormDirty] = useState(false);
  const [leaveRequest, setLeaveRequest] = useState<(() => void) | null>(null);
  const [formResetCount, setFormResetCount] = useState(0);

  // A change locks the page from the first click until its new address is shown, so a double
  // click or a double tap saves, copies or deletes once. The ref covers clicks of the same moment.
  const here = `${pathname}${search}`;
  const changeLock = useRef(false);
  const focusAfterChange = useRef(false);
  const [shownAddress, setShownAddress] = useState(here);
  if (shownAddress !== here) {
    // A new address ends the change and closes the questions that belonged to the previous one.
    setShownAddress(here);
    setIsSaving(false);
    setLeaveRequest(null);
    setPending(null);
  }

  useEffect(() => {
    changeLock.current = false;
    // The pressed button is gone, so the focus moves to the title of the saved record or the copy.
    if (!focusAfterChange.current) {
      return;
    }
    focusAfterChange.current = false;
    // A client route is shown inside its client, so its own title comes before the client's name.
    let title = document.querySelector<HTMLElement>('#main-content .routes-selected__title');
    if (!title) {
      title = document.querySelector<HTMLElement>('#main-content .directory-detail__title');
    }
    if (title) {
      title.setAttribute('tabindex', '-1');
      title.focus();
    } else {
      document.getElementById('main-content')?.focus();
    }
  }, [here]);

  function startChange(): boolean {
    if (changeLock.current) {
      return false;
    }
    changeLock.current = true;
    setIsSaving(true);
    return true;
  }

  /**
   * Ends a change. A failure frees the page at once; a success keeps it locked until the new
   * address is shown, or frees it at once when the page stays on the same address.
   */
  function endChange(target: string | null) {
    if (target !== null && target !== here) {
      focusAfterChange.current = true;
      return;
    }
    if (target !== null) {
      setPending(null);
    }
    changeLock.current = false;
    setIsSaving(false);
  }

  const outlet = useOutletContext<LayoutOutletContext | undefined>();
  let setLayoutGuard: LayoutOutletContext['setLeaveGuard'] = undefined;
  if (outlet) {
    setLayoutGuard = outlet.setLeaveGuard;
  }

  useEffect(() => {
    if (!isFormDirty || !setLayoutGuard) {
      return undefined;
    }
    setLayoutGuard((proceed) => setLeaveRequest(() => proceed));
    return () => setLayoutGuard(null);
  }, [isFormDirty, setLayoutGuard]);

  // Reloading or closing the page warns with the browser's own question.
  useEffect(() => {
    if (!isFormDirty) {
      return undefined;
    }
    function warn(event: BeforeUnloadEvent) {
      event.preventDefault();
      // Older browsers, for example Safari, ask only when a return value is set.
      event.returnValue = '';
    }
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [isFormDirty]);

  /** Runs a way out of the page's own form at once, or after the user agrees to drop the changes. */
  function guardLeave(proceed: () => void) {
    if (!isFormDirty) {
      proceed();
      return;
    }
    setLeaveRequest(() => proceed);
  }

  function leaveForm() {
    const proceed = leaveRequest;
    setLeaveRequest(null);
    setIsFormDirty(false);
    // A way out to the form's own address opens the form again without the dropped changes.
    setFormResetCount(formResetCount + 1);
    if (proceed) {
      proceed();
    }
  }

  function stayInForm() {
    setLeaveRequest(null);
    // An arrow key on the tabs may have moved the focus to a tab that was not chosen.
    window.setTimeout(() => {
      const active = document.activeElement;
      if (active && active.getAttribute('role') === 'tab' && active.getAttribute('aria-selected') !== 'true') {
        document.getElementById(`${TAB_PREFIX}-tab-${tab}`)?.focus();
      }
    }, 0);
  }

  /** A link of the page, for example in the list or the back link, asks first while a form has changes. */
  function guardLinks(event: MouseEvent<HTMLDivElement>) {
    if (!isFormDirty || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    if (!(event.target instanceof Element)) {
      return;
    }
    const link = event.target.closest('a[href]');
    if (!link) {
      return;
    }
    const href = link.getAttribute('href');
    if (!href || !href.startsWith('/')) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    setLeaveRequest(() => () => navigate(href));
  }

  // A route of the address decides its tab by its kind.
  let addressRoute: SavedRoute | null = null;
  if (data && (location.mode === 'route' || location.mode === 'edit-route')) {
    addressRoute = findRoute(data.clientRoutes, location.recordId);
    if (!addressRoute) {
      addressRoute = findRoute(data.ownRoutes, location.recordId);
    }
  }
  let tab: RoutesTab = location.tab;
  if (addressRoute && addressRoute.kind === 'own') {
    tab = 'own';
  }

  function showMessage(path: string, text: string, variant: 'info' | 'error' = 'info') {
    setMessage({ path, text, variant });
  }

  function savedText(text: string): string {
    if (gateway.isPreview) {
      return `${text} ${PREVIEW_SAVE_NOTICE}`;
    }
    return text;
  }

  function changeQuery(query: string) {
    setQueries({ ...queries, [tab]: query });
  }

  function selectTab(id: string) {
    guardLeave(() => {
      setSaveFailed(false);
      if (id === 'own') {
        navigate(tabPath('own'));
      } else if (id === 'places') {
        navigate(tabPath('places'));
      } else {
        navigate(tabPath('client'));
      }
    });
  }

  let messageBanner: ReactNode = null;
  if (message && message.path === pathname) {
    messageBanner = <StatusBanner variant={message.variant} message={message.text} onDismiss={() => setMessage(null)} />;
  }

  /** Runs a change that resolves to the address it opened, and reports a failure on the given address. */
  async function runChange(change: () => Promise<string>, failurePath: string) {
    if (!startChange()) {
      return;
    }
    try {
      const target = await change();
      endChange(target);
    } catch {
      showMessage(failurePath, SAVE_ERROR_MESSAGE, 'error');
      endChange(null);
    }
  }

  async function saveRoute(request: RouteRequest, routeId: string) {
    if (!startChange()) {
      return;
    }
    setSaveFailed(false);
    try {
      let id = routeId;
      if (id) {
        await gateway.updateRoute(id, request);
      } else {
        const created = await gateway.createRoute(request);
        id = created.id;
      }
      await refresh();
      const path = routePath(id);
      showMessage(path, savedText('Reitti tallennettu.'));
      navigate(path);
      endChange(path);
    } catch {
      setSaveFailed(true);
      endChange(null);
    }
  }

  /** A copy is saved at once under the name Kopio – … and opened for editing. */
  function copyRoute(route: SavedRoute) {
    let clientId: number | null = null;
    if (route.clientId !== undefined) {
      clientId = route.clientId;
    }
    const legs: SavedRouteLeg[] = [];
    for (const leg of route.legs) {
      legs.push({ from: leg.from, to: leg.to, distanceKm: leg.distanceKm });
    }
    runChange(async () => {
      let description = '';
      if (route.description) {
        description = route.description;
      }
      const created = await gateway.createRoute({ kind: route.kind, clientId, name: copyName(route.name), description, legs });
      await refresh();
      setSaveFailed(false);
      const path = `${routePath(created.id)}/muokkaa`;
      navigate(path);
      return path;
    }, pathname);
  }

  function openForm(path: string) {
    guardLeave(() => {
      setSaveFailed(false);
      navigate(path);
    });
  }

  function editRoute(route: SavedRoute) {
    openForm(`${routePath(route.id)}/muokkaa`);
  }

  function askDeleteRoute(route: SavedRoute) {
    setPending({ kind: 'route', id: route.id });
  }

  function askDeletePlace(place: SavedPlace) {
    setPending({ kind: 'place', id: place.id });
  }

  async function savePlace(request: PlaceRequest, placeId: string) {
    if (!startChange()) {
      return;
    }
    setSaveFailed(false);
    try {
      let id = placeId;
      if (id) {
        await gateway.updatePlace(id, request);
      } else {
        const created = await gateway.createPlace(request);
        id = created.id;
      }
      await refresh();
      const path = placePath(id);
      showMessage(path, savedText('Kohde tallennettu.'));
      navigate(path);
      endChange(path);
    } catch {
      setSaveFailed(true);
      endChange(null);
    }
  }

  function confirmDelete(loaded: RouteRegisterData) {
    if (!pending) {
      return;
    }
    const target = pending;
    if (target.kind === 'route') {
      let route = findRoute(loaded.clientRoutes, target.id);
      if (!route) {
        route = findRoute(loaded.ownRoutes, target.id);
      }
      if (!route) {
        setPending(null);
        return;
      }
      let after = tabPath('own');
      if (route.kind === 'client' && route.clientId !== undefined) {
        after = clientPath(route.clientId);
      }
      runChange(async () => {
        await gateway.deleteRoute(target.id);
        await refresh();
        showMessage(after, savedText('Reitti poistettu.'));
        navigate(after);
        return after;
      }, pathname);
      return;
    }
    runChange(async () => {
      await gateway.deletePlace(target.id);
      await refresh();
      const after = tabPath('places');
      showMessage(after, savedText('Kohde poistettu.'));
      navigate(after);
      return after;
    }, pathname);
  }

  function cancelForm(fallback: string) {
    setSaveFailed(false);
    navigate(fallback);
  }

  let content: ReactNode;
  let dialog: ReactNode = null;
  let leaveDialog: ReactNode = null;
  if (leaveRequest) {
    leaveDialog = <ConfirmLeave onStay={stayInForm} onLeave={leaveForm} />;
  }
  if (failed && !data) {
    content = (
      <div className="directory-load-error">
        <StatusBanner variant="error" message={LOAD_ERROR_MESSAGE} />
        <Button variant="secondary" onClick={() => refresh()}>
          Yritä uudelleen
        </Button>
      </div>
    );
  } else if (!data) {
    content = <StatusBanner variant="loading" message="Ladataan tietoja…" />;
  } else {
    const allRoutes: SavedRoute[] = [...data.clientRoutes, ...data.ownRoutes];
    const query = queries[tab];
    const items: RouteListItem[] = [];
    let selectedKey = '';
    let detail: ReactNode = null;
    let listProps = {
      label: 'Asiakkaat ja reitit',
      newLabel: 'Uusi asiakasreitti',
      searchLabel: 'Hae asiakasta tai reittiä',
      empty: emptyText(query, 'Ei asiakkaita.', 'Hakua vastaavia asiakkaita tai reittejä ei löytynyt.'),
    };
    let newPath = newRoutePath('client', null);

    if (location.mode === 'new-route' || (location.mode === 'edit-route' && addressRoute)) {
      // The one route form of client and own routes.
      let initial;
      let routeId = '';
      let cancelPath = tabPath(location.newKind);
      if (addressRoute) {
        initial = draftFromRoute(addressRoute);
        routeId = addressRoute.id;
        cancelPath = routePath(addressRoute.id);
      } else {
        const startClient = findRouteClient(data.clients, location.newClientId);
        initial = newRouteDraft(location.newKind, startClient, gateway.distanceKm);
        if (startClient) {
          cancelPath = clientPath(startClient.id);
        }
      }
      let back = null;
      if (isCompact) {
        back = { to: cancelPath, label: 'Takaisin' };
      }
      detail = (
        <RouteForm
          key={`${location.mode}-${routeId}-${location.newKind}-${location.newClientId}-${formResetCount}`}
          route={addressRoute}
          initial={initial}
          clients={data.clients}
          places={data.places}
          distance={gateway.distanceKm}
          exampleDistances={gateway.isPreview}
          back={back}
          isSaving={isSaving}
          saveFailed={saveFailed}
          onSave={(request) => saveRoute(request, routeId)}
          onCancel={() => cancelForm(cancelPath)}
          onDirtyChange={setIsFormDirty}
        />
      );
    }

    if (tab === 'client') {
      const visible = filterRouteClients(data.clients, data.clientRoutes, query);
      let selectedClientId = location.clientId;
      if (addressRoute && addressRoute.clientId !== undefined) {
        selectedClientId = addressRoute.clientId;
      }
      if (location.mode === 'new-route') {
        selectedClientId = location.newClientId;
      }
      if (location.mode === 'browse' && !isCompact && visible.length > 0) {
        selectedClientId = visible[0].id;
      }
      for (const client of visible) {
        items.push({
          key: String(client.id),
          title: client.name,
          detail: routeCountText(routesOfClient(data.clientRoutes, client.id).length),
          icon: UserRound,
          to: clientPath(client.id),
        });
      }
      if (selectedClientId !== null) {
        selectedKey = String(selectedClientId);
      }
      const client = findRouteClient(data.clients, selectedClientId);
      newPath = newRoutePath('client', selectedClientId);
      if (detail === null && client) {
        const routes = routesOfClient(data.clientRoutes, client.id);
        let selected: SavedRoute | null = null;
        if (location.mode === 'route' && addressRoute) {
          selected = addressRoute;
        } else if (!isCompact && routes.length > 0) {
          selected = routes[0];
        }
        if (isCompact && location.mode === 'route' && selected) {
          const route = selected;
          detail = (
            <RouteDetail
              route={route}
              clientName={client.name}
              exampleDistances={gateway.isPreview}
              back={{ to: clientPath(client.id), label: client.name }}
              message={messageBanner}
              isBusy={isSaving}
              onEdit={() => editRoute(route)}
              onCopy={() => copyRoute(route)}
              onDelete={() => askDeleteRoute(route)}
            />
          );
        } else {
          let back = null;
          if (isCompact) {
            back = { to: ROUTES_BASE, label: 'Asiakasreitit' };
          }
          detail = (
            <ClientRoutes
              client={client}
              routes={routes}
              selected={selected}
              isWide={isWide}
              exampleDistances={gateway.isPreview}
              back={back}
              message={messageBanner}
              isBusy={isSaving}
              onEdit={editRoute}
              onCopy={copyRoute}
              onDelete={askDeleteRoute}
            />
          );
        }
      }
    } else if (tab === 'own') {
      listProps = {
        label: 'Omat reitit',
        newLabel: 'Uusi oma reitti',
        searchLabel: 'Hae omista reiteistä',
        empty: emptyText(query, 'Ei omia reittejä.', 'Hakua vastaavia reittejä ei löytynyt.'),
      };
      newPath = newRoutePath('own', null);
      const visible = filterRouteList(data.ownRoutes, query);
      let selected: SavedRoute | null = addressRoute;
      if (location.mode === 'browse' && !isCompact && visible.length > 0) {
        selected = visible[0];
      }
      for (const route of visible) {
        items.push({ key: route.id, title: route.name, detail: routeTotal(route), icon: Route, to: routePath(route.id) });
      }
      if (selected) {
        selectedKey = selected.id;
      }
      if (detail === null && selected) {
        const route = selected;
        let back = null;
        if (isCompact) {
          back = { to: tabPath('own'), label: 'Omat reitit' };
        }
        detail = (
          <RouteDetail
            route={route}
            clientName=""
            exampleDistances={gateway.isPreview}
            back={back}
            message={messageBanner}
            isBusy={isSaving}
            onEdit={() => editRoute(route)}
            onCopy={() => copyRoute(route)}
            onDelete={() => askDeleteRoute(route)}
          />
        );
      }
    } else {
      listProps = {
        label: 'Asiointikohteet',
        newLabel: 'Uusi asiointikohde',
        searchLabel: 'Hae asiointikohdetta',
        empty: emptyText(query, 'Ei asiointikohteita.', 'Hakua vastaavia kohteita ei löytynyt.'),
      };
      newPath = `${ROUTES_BASE}/kohteet/uusi`;
      const visible = filterPlaces(data.places, data.clients, query);
      let selected: SavedPlace | null = null;
      if (location.mode === 'place' || location.mode === 'edit-place') {
        selected = findPlace(data.places, location.recordId);
      }
      if (location.mode === 'browse' && !isCompact && visible.length > 0) {
        selected = visible[0];
      }
      for (const place of visible) {
        const parts: string[] = [];
        if (place.officialName) {
          parts.push(place.officialName);
        }
        if (place.address) {
          parts.push(place.address);
        }
        const item: RouteListItem = {
          key: place.id,
          title: place.alias,
          subtitle: parts.join(', '),
          icon: MapPin,
          to: placePath(place.id),
        };
        const client = findRouteClient(data.clients, place.clientId);
        if (client) {
          item.chip = client.name;
        }
        items.push(item);
      }
      if (selected) {
        selectedKey = selected.id;
      }
      let back = null;
      if (isCompact) {
        back = { to: tabPath('places'), label: 'Asiointikohteet' };
      }
      if (location.mode === 'new-place' || (location.mode === 'edit-place' && selected)) {
        let placeId = '';
        let cancelPath = tabPath('places');
        let editedPlace: SavedPlace | null = null;
        if (location.mode === 'edit-place' && selected) {
          placeId = selected.id;
          cancelPath = placePath(selected.id);
          editedPlace = selected;
        }
        detail = (
          <PlaceForm
            key={`${location.mode}-${placeId}-${formResetCount}`}
            place={editedPlace}
            places={data.places}
            clients={data.clients}
            search={gateway.errandSearch}
            back={back}
            isSaving={isSaving}
            saveFailed={saveFailed}
            onSave={(request) => savePlace(request, placeId)}
            onCancel={() => cancelForm(cancelPath)}
            onDirtyChange={setIsFormDirty}
          />
        );
      } else if (selected) {
        const place = selected;
        detail = (
          <PlaceDetail
            place={place}
            client={findRouteClient(data.clients, place.clientId)}
            usedBy={routesUsingPlace(place.alias, allRoutes)}
            clients={data.clients}
            back={back}
            message={messageBanner}
            isBusy={isSaving}
            onEdit={() => openForm(`${placePath(place.id)}/muokkaa`)}
            onDelete={() => askDeletePlace(place)}
          />
        );
      }
    }

    if (detail === null) {
      if (location.mode === 'browse') {
        detail = (
          <div className="directory-detail__empty">
            {messageBanner}
            <p>{listProps.empty}</p>
          </div>
        );
      } else {
        detail = (
          <div className="directory-detail__empty">
            <p>Reittiä tai kohdetta ei löytynyt.</p>
            <Button variant="secondary" onClick={() => navigate(tabPath(tab))}>
              Näytä luettelo
            </Button>
          </div>
        );
      }
    }

    const list = (
      <Card as="div" className="directory-list routes-list">
        <RouteList
          idPrefix={`routes-${tab}`}
          label={listProps.label}
          newLabel={listProps.newLabel}
          searchLabel={listProps.searchLabel}
          emptyText={listProps.empty}
          items={items}
          selectedKey={selectedKey}
          query={query}
          onNew={() => openForm(newPath)}
          onQueryChange={changeQuery}
        />
      </Card>
    );
    const layout = <DirectoryLayout list={list} detail={detail} isBrowsing={location.mode === 'browse'} />;

    if (pending) {
      dialog = pendingDialog(pending, data, allRoutes, isSaving, () => setPending(null), () => confirmDelete(data));
    }

    // A compact screen shows the tabs with the list; a record or a form has its own back link.
    // The elements stay the same on every width, so an open form keeps what was typed when the
    // width crosses the compact limit, for example when a tablet is turned or the page is zoomed.
    const showTabs = !isCompact || location.mode === 'browse';
    let tabList: ReactNode = null;
    let compactMessage: ReactNode = null;
    if (showTabs) {
      tabList = (
        <Tabs idPrefix={TAB_PREFIX} label="Reittien välilehdet" tabs={routeTabs} selectedId={tab} onSelect={selectTab} />
      );
      // A compact list hides the detail column, so a message of the list address shows above the list.
      if (isCompact) {
        compactMessage = messageBanner;
      }
    }
    const panels: ReactNode[] = [];
    for (const item of routeTabs) {
      let panelContent = null;
      if (item.id === tab) {
        panelContent = layout;
      }
      panels.push(
        <TabPanel key={item.id} idPrefix={TAB_PREFIX} id={item.id} selectedId={tab} withoutTabs={!showTabs}>
          {panelContent}
        </TabPanel>,
      );
    }
    content = (
      <div className="routes-register" onClickCapture={guardLinks}>
        {tabList}
        {compactMessage}
        {panels}
      </div>
    );
  }

  return (
    <PageContainer width="wide" className="routes-page" header={<PageHeader title="Reitit" icon={Route} />}>
      {content}
      {dialog}
      {leaveDialog}
    </PageContainer>
  );
}

/** The confirmation of a deletion. A place used by routes names them; the routes keep their legs. */
function pendingDialog(
  pending: PendingDelete,
  data: RouteRegisterData,
  allRoutes: SavedRoute[],
  isBusy: boolean,
  onCancel: () => void,
  onConfirm: () => void,
): ReactNode {
  if (pending.kind === 'route') {
    const route = findRoute(allRoutes, pending.id);
    if (!route) {
      return null;
    }
    return (
      <ConfirmDelete
        title="Poistetaanko reitti?"
        subtitle={route.name}
        text="Reitti poistetaan. Aiemmin kirjatut matkat eivät muutu."
        confirmLabel="Poista reitti"
        isBusy={isBusy}
        onCancel={onCancel}
        onConfirm={onConfirm}
      />
    );
  }
  const place = findPlace(data.places, pending.id);
  if (!place) {
    return null;
  }
  const usedBy = routesUsingPlace(place.alias, allRoutes);
  let text = 'Kohdetta ei käytetä tallennetuilla reiteillä.';
  let list = null;
  if (usedBy.length > 0) {
    text = 'Kohde on käytössä näillä reiteillä. Reitit säilyttävät tallennetut osuutensa.';
    list = (
      <ul className="routes-dialog__list">
        {usedBy.map((route) => (
          <li key={route.id}>{routeLabel(route, data.clients)}</li>
        ))}
      </ul>
    );
  }
  return (
    <ConfirmDelete
      title="Poistetaanko kohde?"
      subtitle={place.alias}
      text={text}
      confirmLabel="Poista kohde"
      isBusy={isBusy}
      onCancel={onCancel}
      onConfirm={onConfirm}
    >
      {list}
    </ConfirmDelete>
  );
}
