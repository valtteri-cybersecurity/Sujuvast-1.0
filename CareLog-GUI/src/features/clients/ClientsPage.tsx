import { useCallback, useEffect, useState } from 'react';
import { UserRound, Users } from 'lucide-react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { Button } from '../../components/Button';
import { PageContainer } from '../../components/PageContainer';
import { PageHeader } from '../../components/PageHeader';
import { StatusBanner } from '../../components/StatusBanner';
import { useCompactLayout } from '../../hooks/useCompactLayout';
import type { ClientCreateRequest, ClientRecord } from '../../types/client';
import type { SavedRoute } from '../../types/visit';
import type { ServiceGateway } from '../services/serviceGateway';
import { DirectoryLayout } from '../directory/DirectoryLayout';
import { DirectoryList } from '../directory/DirectoryList';
import type { DirectoryItem } from '../directory/DirectoryList';
import type { DirectoryFilter } from '../directory/directoryRules';
import {
  LOAD_ERROR_MESSAGE,
  PREVIEW_SAVE_NOTICE,
  CHANGE_UNCONFIRMED_MESSAGE,
  CLIENT_UNCONFIRMED_MESSAGE,
  saveErrorMessage,
  parseDirectoryPath,
} from '../directory/directoryRules';
import { useLoadedData } from '../directory/useLoadedData';
import { ClientDetail } from './ClientDetail';
import type { ClientTab } from './ClientDetail';
import { ClientForm } from './ClientForm';
import type { ClientGateway } from './clientGateway';
import { clientName, filterClients, findClient } from './clientRules';

const BASE_PATH = '/asiakkaat';

interface ClientsPageProps {
  clientGateway: ClientGateway;
  serviceGateway: ServiceGateway;
}

/** A message that belongs to one address, so that it disappears when the user moves on. */
interface PageMessage {
  path: string;
  text: string;
  variant: 'info' | 'error';
}

/** The saved routes of one client, loaded again whenever another client is opened. */
function useClientRoutes(gateway: ClientGateway, clientId: number | null) {
  const [loaded, setLoaded] = useState<{ clientId: number; routes: SavedRoute[] } | null>(null);

  useEffect(() => {
    if (clientId === null) {
      return undefined;
    }
    let isCurrent = true;
    gateway
      .loadClientRoutes(clientId)
      .then((routes) => {
        if (isCurrent) {
          setLoaded({ clientId, routes });
        }
      })
      .catch(() => {
        if (isCurrent) {
          setLoaded(null);
        }
      });
    return () => {
      isCurrent = false;
    };
  }, [gateway, clientId]);

  if (loaded && loaded.clientId === clientId) {
    return loaded.routes;
  }
  return null;
}

/** Asiakkaat: browse, search, add, view, edit, archive and restore clients. */
export function ClientsPage({ clientGateway, serviceGateway }: ClientsPageProps) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const params = useParams();
  const isCompact = useCompactLayout();
  const location = parseDirectoryPath(params['*']);

  const load = useCallback(async () => {
    const clients = await clientGateway.loadClients();
    const services = await serviceGateway.loadServices();
    return { clients, services };
  }, [clientGateway, serviceGateway]);
  const { data, failed, refresh } = useLoadedData(load);

  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<DirectoryFilter>('active');
  const [message, setMessage] = useState<PageMessage | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const canArchive = clientGateway.restoreClient !== null;
  // The id of the client whose additional options are open.
  const [moreOpenFor, setMoreOpenFor] = useState<number | null>(null);
  // The chosen tab of the client details stays chosen when another client is opened.
  const [tab, setTab] = useState<ClientTab>('basic');

  let visible: ClientRecord[] = [];
  if (data) {
    visible = filterClients(data.clients, query, filter);
  }

  // A wide screen shows the first client of the list beside it until another one is chosen.
  let selectedId = location.id;
  if (location.mode === 'browse' && !isCompact && visible.length > 0) {
    selectedId = visible[0].id;
  }
  let selected: ClientRecord | null = null;
  let selectedClientId: number | null = null;
  if (data) {
    selected = findClient(data.clients, selectedId);
  }
  if (selected) {
    selectedClientId = selected.id;
  }
  const routes = useClientRoutes(clientGateway, selectedClientId);

  function showMessage(path: string, text: string, variant: 'info' | 'error' = 'info') {
    setMessage({ path, text, variant });
  }

  function savedText(text: string): string {
    if (clientGateway.isPreview) {
      return `${text} ${PREVIEW_SAVE_NOTICE}`;
    }
    return text;
  }

  function openNew() {
    setSaveError(null);
    navigate(`${BASE_PATH}/uusi`);
  }

  function openEdit(clientId: number) {
    setSaveError(null);
    navigate(`${BASE_PATH}/${clientId}/muokkaa`);
  }

  function cancelForm() {
    setSaveError(null);
    if (location.mode === 'edit' && location.id !== null) {
      navigate(`${BASE_PATH}/${location.id}`);
    } else {
      navigate(BASE_PATH);
    }
  }

  async function saveClient(request: ClientCreateRequest, serviceIds: number[]) {
    if (isSaving) {
      return;
    }
    setIsSaving(true);
    setSaveError(null);
    try {
      let clientId = 0;
      if (location.mode === 'edit' && selected) {
        clientId = selected.id;
        await clientGateway.updateClient(clientId, request);
      } else {
        const created = await clientGateway.createClient(request);
        clientId = created.id;
        setFilter('active');
        setQuery('');
      }
      if (clientGateway.linkServices !== null) {
        await clientGateway.linkServices(clientId, serviceIds);
      }
      await refresh();
      const path = `${BASE_PATH}/${clientId}`;
      showMessage(path, savedText('Asiakas tallennettu.'));
      navigate(path);
    } catch (error) {
      let unconfirmed = CLIENT_UNCONFIRMED_MESSAGE;
      if (location.mode === 'edit') {
        unconfirmed = CHANGE_UNCONFIRMED_MESSAGE;
      }
      setSaveError(saveErrorMessage(error, unconfirmed));
      // The list is loaded again, so that it shows whether the client was saved after all.
      await refresh();
    } finally {
      setIsSaving(false);
    }
  }

  async function changeArchived(clientId: number, archived: boolean) {
    // Archiving is offered only when it can be undone.
    const restoreClient = clientGateway.restoreClient;
    if (isSaving || restoreClient === null) {
      return;
    }
    setIsSaving(true);
    const path = `${BASE_PATH}/${clientId}`;
    try {
      if (archived) {
        await clientGateway.archiveClient(clientId);
      } else {
        await restoreClient(clientId);
      }
      await refresh();
      if (archived) {
        showMessage(path, savedText('Asiakas arkistoitu.'));
      } else {
        showMessage(path, savedText('Asiakas palautettu aktiiviseksi.'));
      }
    } catch (error) {
      showMessage(path, saveErrorMessage(error, CHANGE_UNCONFIRMED_MESSAGE), 'error');
      await refresh();
    } finally {
      setIsSaving(false);
    }
    // The client stays open, so that the change can be undone at once.
    setMoreOpenFor(clientId);
    navigate(path);
  }

  let back = null;
  if (isCompact) {
    back = { to: BASE_PATH, label: 'Asiakkaat' };
  }

  let messageBanner = null;
  if (message && message.path === pathname) {
    messageBanner = <StatusBanner variant={message.variant} message={message.text} onDismiss={() => setMessage(null)} />;
  }

  const items: DirectoryItem[] = [];
  for (const client of visible) {
    items.push({ id: client.id, title: clientName(client), to: `${BASE_PATH}/${client.id}` });
  }

  let content;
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
    let emptyText = 'Ei asiakkaita.';
    if (query.trim()) {
      emptyText = 'Hakua vastaavia asiakkaita ei löytynyt.';
    } else if (filter === 'archived') {
      emptyText = 'Ei arkistoituja asiakkaita.';
    }
    const list = (
      <DirectoryList
        idPrefix="clients"
        label="Asiakaslista"
        newLabel="Uusi asiakas"
        searchLabel="Hae asiakasta"
        countLabel="Asiakkaita"
        emptyText={emptyText}
        icon={UserRound}
        items={items}
        selectedId={selectedId}
        query={query}
        filter={filter}
        onNew={openNew}
        onQueryChange={setQuery}
        onFilterChange={setFilter}
        hasArchive={canArchive}
      />
    );

    let detail;
    if (location.mode === 'new') {
      detail = (
        <ClientForm
          key="new"
          client={null}
          services={data.services}
          canLinkServices={clientGateway.linkServices !== null}
          back={back}
          isSaving={isSaving}
          saveError={saveError}
          onSave={saveClient}
          onCancel={cancelForm}
        />
      );
    } else if (location.mode === 'edit' && selected) {
      detail = (
        <ClientForm
          key={`edit-${selected.id}`}
          client={selected}
          services={data.services}
          canLinkServices={clientGateway.linkServices !== null}
          back={back}
          isSaving={isSaving}
          saveError={saveError}
          onSave={saveClient}
          onCancel={cancelForm}
        />
      );
    } else if (selected) {
      const clientId = selected.id;
      detail = (
        <ClientDetail
          client={selected}
          services={data.services}
          routes={routes}
          back={back}
          message={messageBanner}
          isMoreOpen={moreOpenFor === clientId}
          isBusy={isSaving}
          tab={tab}
          onTabChange={setTab}
          onEdit={() => openEdit(clientId)}
          onToggleMore={() => {
            if (moreOpenFor === clientId) {
              setMoreOpenFor(null);
            } else {
              setMoreOpenFor(clientId);
            }
          }}
          onArchive={() => changeArchived(clientId, true)}
          onRestore={() => changeArchived(clientId, false)}
          canArchive={canArchive}
        />
      );
    } else if (location.mode === 'browse') {
      detail = <p className="directory-detail__empty">{emptyText}</p>;
    } else {
      detail = (
        <div className="directory-detail__empty">
          <p>Asiakasta ei löytynyt.</p>
          <Button variant="secondary" onClick={() => navigate(BASE_PATH)}>
            Näytä asiakkaat
          </Button>
        </div>
      );
    }

    content = <DirectoryLayout list={list} detail={detail} isBrowsing={location.mode === 'browse'} />;
  }

  return (
    <PageContainer width="wide" header={<PageHeader title="Asiakkaat" icon={Users} />}>
      {content}
    </PageContainer>
  );
}
