import { useCallback, useState } from 'react';
import { Layers3 } from 'lucide-react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { Button } from '../../components/Button';
import { PageContainer } from '../../components/PageContainer';
import { PageHeader } from '../../components/PageHeader';
import { StatusBanner } from '../../components/StatusBanner';
import { useCompactLayout } from '../../hooks/useCompactLayout';
import { useWideLayout } from '../../hooks/useWideLayout';
import type { ServiceCreateRequest, ServiceRecord } from '../../types/service';
import { DirectoryLayout } from '../directory/DirectoryLayout';
import { DirectoryList } from '../directory/DirectoryList';
import type { DirectoryItem } from '../directory/DirectoryList';
import type { DirectoryFilter } from '../directory/directoryRules';
import {
  LOAD_ERROR_MESSAGE,
  PREVIEW_SAVE_NOTICE,
  SAVE_ERROR_MESSAGE,
  parseDirectoryPath,
} from '../directory/directoryRules';
import { useLoadedData } from '../directory/useLoadedData';
import { ServiceDetail } from './ServiceDetail';
import { ServiceForm } from './ServiceForm';
import { ServiceTable } from './ServiceTable';
import type { ServiceGateway } from './serviceGateway';
import { filterServices, findService, formatHourlyRate } from './serviceRules';

const BASE_PATH = '/palvelut';

interface ServicesPageProps {
  gateway: ServiceGateway;
}

/** A message that belongs to one address, so that it disappears when the user moves on. */
interface PageMessage {
  path: string;
  text: string;
  variant: 'info' | 'error';
}

/** Palvelut: browse, search, add, view, edit, archive and restore services. */
export function ServicesPage({ gateway }: ServicesPageProps) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const params = useParams();
  const isCompact = useCompactLayout();
  // A wide screen lists the services as a table; a record opens beside the list.
  const isWide = useWideLayout();
  const location = parseDirectoryPath(params['*']);

  const load = useCallback(() => gateway.loadServices(), [gateway]);
  const { data, failed, refresh } = useLoadedData(load);

  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<DirectoryFilter>('active');
  const [message, setMessage] = useState<PageMessage | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  // The id of the service whose additional options are open.
  const [moreOpenFor, setMoreOpenFor] = useState<number | null>(null);

  let visible: ServiceRecord[] = [];
  if (data) {
    visible = filterServices(data, query, filter);
  }

  // A wide screen shows the first service of the list beside it until another one is chosen.
  let selectedId = location.id;
  if (location.mode === 'browse' && !isCompact && !isWide && visible.length > 0) {
    selectedId = visible[0].id;
  }
  let selected: ServiceRecord | null = null;
  if (data) {
    selected = findService(data, selectedId);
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

  function openNew() {
    setSaveFailed(false);
    navigate(`${BASE_PATH}/uusi`);
  }

  function openEdit(serviceId: number) {
    setSaveFailed(false);
    navigate(`${BASE_PATH}/${serviceId}/muokkaa`);
  }

  function cancelForm() {
    setSaveFailed(false);
    if (location.mode === 'edit' && location.id !== null) {
      navigate(`${BASE_PATH}/${location.id}`);
    } else {
      navigate(BASE_PATH);
    }
  }

  async function saveService(request: ServiceCreateRequest) {
    if (isSaving) {
      return;
    }
    setIsSaving(true);
    setSaveFailed(false);
    try {
      let serviceId = 0;
      if (location.mode === 'edit' && selected) {
        serviceId = selected.id;
        await gateway.updateService(serviceId, request);
      } else {
        const created = await gateway.createService(request);
        serviceId = created.id;
        setFilter('active');
        setQuery('');
      }
      await refresh();
      const path = `${BASE_PATH}/${serviceId}`;
      showMessage(path, savedText('Palvelu tallennettu.'));
      navigate(path);
    } catch {
      setSaveFailed(true);
    } finally {
      setIsSaving(false);
    }
  }

  /** The table keeps its own address; the details open the service, so that it can be undone there. */
  async function changeArchived(serviceId: number, archived: boolean, fromTable = false) {
    if (isSaving) {
      return;
    }
    setIsSaving(true);
    let path = `${BASE_PATH}/${serviceId}`;
    if (fromTable) {
      path = BASE_PATH;
    }
    try {
      if (archived) {
        await gateway.archiveService(serviceId);
      } else {
        await gateway.restoreService(serviceId);
      }
      await refresh();
      if (archived) {
        showMessage(path, savedText('Palvelu arkistoitu.'));
      } else {
        showMessage(path, savedText('Palvelu palautettu aktiiviseksi.'));
      }
    } catch {
      showMessage(path, SAVE_ERROR_MESSAGE, 'error');
    } finally {
      setIsSaving(false);
    }
    // The service stays open, so that the change can be undone at once.
    setMoreOpenFor(serviceId);
    if (!fromTable) {
      navigate(path);
    }
  }

  function toggleMore(serviceId: number) {
    if (moreOpenFor === serviceId) {
      setMoreOpenFor(null);
    } else {
      setMoreOpenFor(serviceId);
    }
  }

  function pathOf(serviceId: number): string {
    return `${BASE_PATH}/${serviceId}`;
  }

  let back = null;
  if (isCompact) {
    back = { to: BASE_PATH, label: 'Palvelut' };
  }

  let messageBanner = null;
  if (message && message.path === pathname) {
    messageBanner = <StatusBanner variant={message.variant} message={message.text} onDismiss={() => setMessage(null)} />;
  }

  const items: DirectoryItem[] = [];
  for (const service of visible) {
    items.push({
      id: service.id,
      title: service.name,
      detail: formatHourlyRate(service.defaultHourlyRate),
      to: `${BASE_PATH}/${service.id}`,
    });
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
    let emptyText = 'Ei palveluita.';
    if (query.trim()) {
      emptyText = 'Hakua vastaavia palveluita ei löytynyt.';
    } else if (filter === 'archived') {
      emptyText = 'Ei arkistoituja palveluita.';
    }
    const list = (
      <DirectoryList
        idPrefix="services"
        label="Palvelulista"
        newLabel="Uusi palvelu"
        searchLabel="Hae palvelua"
        countLabel="Palveluita"
        emptyText={emptyText}
        icon={Layers3}
        items={items}
        selectedId={selectedId}
        query={query}
        filter={filter}
        onNew={openNew}
        onQueryChange={setQuery}
        onFilterChange={setFilter}
      />
    );

    let detail;
    if (location.mode === 'new') {
      detail = (
        <ServiceForm
          key="new"
          service={null}
          back={back}
          isSaving={isSaving}
          saveFailed={saveFailed}
          onSave={saveService}
          onCancel={cancelForm}
        />
      );
    } else if (location.mode === 'edit' && selected) {
      detail = (
        <ServiceForm
          key={`edit-${selected.id}`}
          service={selected}
          back={back}
          isSaving={isSaving}
          saveFailed={saveFailed}
          onSave={saveService}
          onCancel={cancelForm}
        />
      );
    } else if (selected) {
      const serviceId = selected.id;
      detail = (
        <ServiceDetail
          service={selected}
          back={back}
          message={messageBanner}
          isMoreOpen={moreOpenFor === serviceId}
          isBusy={isSaving}
          onEdit={() => openEdit(serviceId)}
          onToggleMore={() => toggleMore(serviceId)}
          onArchive={() => changeArchived(serviceId, true)}
          onRestore={() => changeArchived(serviceId, false)}
        />
      );
    } else if (location.mode === 'browse') {
      detail = <p className="directory-detail__empty">{emptyText}</p>;
    } else {
      detail = (
        <div className="directory-detail__empty">
          <p>Palvelua ei löytynyt.</p>
          <Button variant="secondary" onClick={() => navigate(BASE_PATH)}>
            Näytä palvelut
          </Button>
        </div>
      );
    }

    if (location.mode === 'browse' && isWide) {
      content = (
        <ServiceTable
          services={visible}
          emptyText={emptyText}
          query={query}
          filter={filter}
          message={messageBanner}
          moreOpenFor={moreOpenFor}
          isBusy={isSaving}
          pathOf={pathOf}
          onNew={openNew}
          onQueryChange={setQuery}
          onFilterChange={setFilter}
          onOpen={(serviceId) => navigate(pathOf(serviceId))}
          onEdit={openEdit}
          onToggleMore={toggleMore}
          onArchive={(serviceId) => changeArchived(serviceId, true, true)}
          onRestore={(serviceId) => changeArchived(serviceId, false, true)}
        />
      );
    } else {
      content = <DirectoryLayout list={list} detail={detail} isBrowsing={location.mode === 'browse'} />;
    }
  }

  return (
    <PageContainer width="wide" header={<PageHeader title="Palvelut" icon={Layers3} />}>
      {content}
    </PageContainer>
  );
}
