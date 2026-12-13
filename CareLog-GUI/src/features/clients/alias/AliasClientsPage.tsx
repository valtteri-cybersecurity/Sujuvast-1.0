import { useCallback, useState } from 'react';
import { Pencil, UserRound, Users } from 'lucide-react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { Button } from '../../../components/Button';
import { PageContainer } from '../../../components/PageContainer';
import { PageHeader } from '../../../components/PageHeader';
import { StatusBanner } from '../../../components/StatusBanner';
import { useCompactLayout } from '../../../hooks/useCompactLayout';
import type { AliasClientRecord } from '../../../types/aliasClient';
import { DetailHeader } from '../../directory/DetailHeader';
import { DirectoryLayout } from '../../directory/DirectoryLayout';
import { DirectoryList } from '../../directory/DirectoryList';
import type { DirectoryItem } from '../../directory/DirectoryList';
import {
  CHANGE_UNCONFIRMED_MESSAGE,
  CLIENT_UNCONFIRMED_MESSAGE,
  LOAD_ERROR_MESSAGE,
  PREVIEW_SAVE_NOTICE,
  parseDirectoryPath,
  saveErrorMessage,
} from '../../directory/directoryRules';
import { useLoadedData } from '../../directory/useLoadedData';
import type { AliasClientGateway } from './aliasClientGateway';
import { AliasClientForm } from './AliasClientForm';
import { filterAliasClients } from './aliasRules';

const BASE_PATH = '/asiakkaat';

interface AliasClientsPageProps {
  gateway: AliasClientGateway;
}

/** A message that belongs to one address, so that it disappears when the user moves on. */
interface PageMessage {
  path: string;
  text: string;
}

function findAliasClient(clients: AliasClientRecord[], clientId: number | null): AliasClientRecord | null {
  for (const client of clients) {
    if (client.id === clientId) {
      return client;
    }
  }
  return null;
}

/** Asiakkaat of Sujuvast 1.0: browse, search, add and rename clients by nickname. */
export function AliasClientsPage({ gateway }: AliasClientsPageProps) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const params = useParams();
  const isCompact = useCompactLayout();
  const location = parseDirectoryPath(params['*']);

  const load = useCallback(() => gateway.loadClients(), [gateway]);
  const { data, failed, refresh } = useLoadedData(load);

  const [query, setQuery] = useState('');
  const [message, setMessage] = useState<PageMessage | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  let visible: AliasClientRecord[] = [];
  if (data) {
    visible = filterAliasClients(data, query);
  }

  // A wide screen shows the first client of the list beside it until another one is chosen.
  let selectedId = location.id;
  if (location.mode === 'browse' && !isCompact && visible.length > 0) {
    selectedId = visible[0].id;
  }
  let selected: AliasClientRecord | null = null;
  if (data) {
    selected = findAliasClient(data, selectedId);
  }

  function openForm(path: string) {
    setSaveError(null);
    navigate(path);
  }

  function cancelForm() {
    if (location.mode === 'edit' && location.id !== null) {
      openForm(`${BASE_PATH}/${location.id}`);
    } else {
      openForm(BASE_PATH);
    }
  }

  async function save(nickname: string) {
    if (isSaving) {
      return;
    }
    setIsSaving(true);
    setSaveError(null);
    try {
      let clientId = 0;
      if (location.mode === 'edit' && selected) {
        clientId = selected.id;
        await gateway.updateClient(clientId, nickname);
      } else {
        const created = await gateway.createClient(nickname);
        clientId = created.id;
        setQuery('');
      }
      await refresh();
      const path = `${BASE_PATH}/${clientId}`;
      let text = 'Asiakas tallennettu.';
      if (gateway.isPreview) {
        text = `${text} ${PREVIEW_SAVE_NOTICE}`;
      }
      setMessage({ path, text });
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

  let back = null;
  if (isCompact) {
    back = { to: BASE_PATH, label: 'Asiakkaat' };
  }

  const items: DirectoryItem[] = [];
  for (const client of visible) {
    items.push({ id: client.id, title: client.nickname, to: `${BASE_PATH}/${client.id}` });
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
        filter="active"
        onNew={() => openForm(`${BASE_PATH}/uusi`)}
        onQueryChange={setQuery}
        onFilterChange={() => {}}
        hasArchive={false}
      />
    );

    let detail;
    if (location.mode === 'new') {
      detail = (
        <AliasClientForm
          key="new"
          client={null}
          back={back}
          isSaving={isSaving}
          saveError={saveError}
          onSave={save}
          onCancel={cancelForm}
        />
      );
    } else if (location.mode === 'edit' && selected) {
      detail = (
        <AliasClientForm
          key={`edit-${selected.id}`}
          client={selected}
          back={back}
          isSaving={isSaving}
          saveError={saveError}
          onSave={save}
          onCancel={cancelForm}
        />
      );
    } else if (selected) {
      const clientId = selected.id;
      let messageBanner = null;
      if (message && message.path === pathname) {
        messageBanner = <StatusBanner variant="info" message={message.text} onDismiss={() => setMessage(null)} />;
      }
      const actions = (
        <Button variant="brand" icon={Pencil} onClick={() => openForm(`${BASE_PATH}/${clientId}/muokkaa`)}>
          Muokkaa
        </Button>
      );
      detail = (
        <article className="directory-detail" aria-label={selected.nickname}>
          <DetailHeader icon={UserRound} title={selected.nickname} back={back} actions={actions} />
          {messageBanner}
        </article>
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
