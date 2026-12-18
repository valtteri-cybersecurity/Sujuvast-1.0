import { useEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { MapPin, Plus, Search, X } from 'lucide-react';
import { StatusBanner } from '../../../components/StatusBanner';
import type { ErrandPlace } from '../../../types/visit';
import type { ErrandSearchProvider } from '../visitGateway';
import { MAXIMUM_LOCATION_LENGTH } from '../visitRules';

const MAXIMUM_QUERY_LENGTH = 100;

interface AddPlacePanelProps {
  /** Starts the ids of the fields. */
  idPrefix: string;
  search: ErrandSearchProvider | null;
  /** The client's area for the search, or empty. Never a name. */
  area: string;
  onAdd: (found: ErrandPlace | null, name: string) => Promise<void>;
  onCancel: () => void;
  /** A mark on every result, for example Esimerkkihakutulos. None by default. */
  resultTag?: string;
  /** The text of the button that takes the named place. */
  addLabel?: string;
}

/**
 * Adds an errand place: it is found as in a map search and then given a name of the
 * user's own, for example Hilman lähikauppa for S-market. The search receives only the
 * search text and the client's area. Without a search the place is only named.
 */
export function AddPlacePanel({
  idPrefix,
  search,
  area,
  onAdd,
  onCancel,
  resultTag = '',
  addLabel = 'Lisää kohde',
}: AddPlacePanelProps) {
  const [text, setText] = useState('');
  const [results, setResults] = useState<ErrandPlace[] | null>(null);
  const [isSearching, setIsSearching] = useState(false);
  const [found, setFound] = useState<ErrandPlace | null>(null);
  const [name, setName] = useState('');
  const [problem, setProblem] = useState('');
  const [nameProblem, setNameProblem] = useState('');
  // Only the answer to the latest search is shown.
  const latestSearch = useRef(0);
  const nameRef = useRef<HTMLInputElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const searchId = `${idPrefix}-search`;
  const nameId = `${idPrefix}-name`;
  const resultsId = `${idPrefix}-results`;

  // The panel opens on its first field.
  useEffect(() => {
    if (searchRef.current) {
      searchRef.current.focus();
    } else {
      nameRef.current?.focus();
    }
  }, []);

  async function runSearch() {
    if (!search || isSearching) {
      return;
    }
    const query = text.trim();
    if (!query) {
      setProblem('Kirjoita hakusana, esimerkiksi apteekki.');
      return;
    }
    if (Array.from(query).length > MAXIMUM_QUERY_LENGTH) {
      setProblem('Hakusana voi olla enintään 100 merkkiä.');
      return;
    }
    setProblem('');
    latestSearch.current += 1;
    const searchNumber = latestSearch.current;
    setIsSearching(true);
    try {
      const places = await search.search({ text: query, area });
      if (searchNumber === latestSearch.current) {
        setResults(places);
      }
    } catch {
      if (searchNumber === latestSearch.current) {
        setResults(null);
        setProblem('Haku ei onnistunut. Yritä myöhemmin uudelleen.');
      }
    } finally {
      if (searchNumber === latestSearch.current) {
        setIsSearching(false);
      }
    }
  }

  // Enter searches or adds instead of saving the form.
  function handleSearchKey(event: KeyboardEvent) {
    if (event.key === 'Enter') {
      event.preventDefault();
      runSearch();
    }
  }

  function choose(place: ErrandPlace) {
    setFound(place);
    setName(place.name);
    setResults(null);
    window.setTimeout(() => nameRef.current?.focus(), 0);
  }

  async function add() {
    const trimmed = name.trim();
    if (!trimmed) {
      setNameProblem('Anna kohteelle nimi.');
      return;
    }
    if (Array.from(trimmed).length > MAXIMUM_LOCATION_LENGTH) {
      setNameProblem('Nimi voi olla enintään 255 merkkiä.');
      return;
    }
    await onAdd(found, trimmed);
  }

  function handleNameKey(event: KeyboardEvent) {
    if (event.key === 'Enter') {
      event.preventDefault();
      add();
    }
  }

  let searchPart = null;
  if (search) {
    let problemMessage = null;
    let describedBy: string | undefined;
    if (problem) {
      describedBy = `${searchId}-error`;
      problemMessage = (
        <p className="form-field__error" id={describedBy} role="alert">
          {problem}
        </p>
      );
    }
    let previewNote = null;
    if (search.isPreview) {
      previewNote = <p className="visit-mode-note">Esikatselu: esimerkkitulokset. Google Maps ei ole vielä käytössä.</p>;
    }
    let resultList = null;
    if (isSearching) {
      resultList = <StatusBanner variant="loading" message="Haetaan kohteita…" />;
    } else if (results !== null && results.length === 0) {
      resultList = <p className="visit-mode-note">Kohteita ei löytynyt. Kokeile toista hakusanaa.</p>;
    } else if (results !== null) {
      let tag = null;
      if (resultTag) {
        tag = <span className="visit-pick__tag">{resultTag}</span>;
      }
      resultList = (
        <div className="visit-picks" role="group" aria-labelledby={resultsId}>
          <p className="form-field__label visit-errand__results" id={resultsId}>
            Hakutulokset
          </p>
          {results.map((place) => (
            <button type="button" key={place.id} className="visit-pick" onClick={() => choose(place)}>
              <MapPin className="visit-pick__icon" aria-hidden="true" />
              <span className="visit-pick__text">
                <span className="visit-pick__title">{place.name}</span>
                <span className="visit-pick__meta">
                  <span>{place.address}</span>
                  {tag}
                </span>
              </span>
            </button>
          ))}
        </div>
      );
    }
    searchPart = (
      <>
        <div className="form-field">
          <label className="form-field__label" htmlFor={searchId}>
            Asiointikohde
          </label>
          <div className="visit-errand__row">
            <input
              id={searchId}
              ref={searchRef}
              className="visit-control"
              type="search"
              autoComplete="off"
              maxLength={MAXIMUM_QUERY_LENGTH}
              placeholder="Esimerkiksi apteekki"
              value={text}
              aria-invalid={Boolean(problem)}
              aria-describedby={describedBy}
              onChange={(event) => {
                setProblem('');
                setText(event.target.value);
              }}
              onKeyDown={handleSearchKey}
            />
            <button type="button" className="visit-legs__add visit-errand__button" onClick={runSearch}>
              <Search aria-hidden="true" />
              Hae
            </button>
          </div>
          {problemMessage}
        </div>
        {previewNote}
        {resultList}
      </>
    );
  }

  // The name is asked once a place is found, or at once when there is no search.
  let namePart = null;
  if (!search || found) {
    let foundText = null;
    if (found) {
      foundText = (
        <p className="visit-mode-note">
          {found.name}, {found.address}
        </p>
      );
    }
    let nameError = null;
    let nameDescribedBy: string | undefined;
    if (nameProblem) {
      nameDescribedBy = `${nameId}-error`;
      nameError = (
        <p className="form-field__error" id={nameDescribedBy} role="alert">
          {nameProblem}
        </p>
      );
    }
    namePart = (
      <div className="form-field">
        {foundText}
        <label className="form-field__label" htmlFor={nameId}>
          Oma nimi kohteelle
        </label>
        <input
          id={nameId}
          ref={nameRef}
          className="visit-control"
          type="text"
          autoComplete="off"
          maxLength={MAXIMUM_LOCATION_LENGTH}
          placeholder="Esimerkiksi Hilman lähikauppa"
          value={name}
          aria-invalid={Boolean(nameProblem)}
          aria-describedby={nameDescribedBy}
          onChange={(event) => {
            setNameProblem('');
            setName(event.target.value);
          }}
          onKeyDown={handleNameKey}
        />
        {nameError}
      </div>
    );
  }

  let addButton = null;
  if (namePart) {
    addButton = (
      <button type="button" className="visit-legs__add" onClick={add}>
        <Plus aria-hidden="true" />
        {addLabel}
      </button>
    );
  }

  return (
    <div className="visit-errand" role="group" aria-label="Lisää uusi kohde">
      {searchPart}
      {namePart}
      <div className="visit-errand__actions">
        {addButton}
        <button type="button" className="visit-legs__add" onClick={onCancel}>
          <X aria-hidden="true" />
          Peruuta
        </button>
      </div>
    </div>
  );
}
