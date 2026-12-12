import { Plus } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { SearchField } from '../../components/SearchField';
import type { DirectoryFilter } from './directoryRules';

export interface DirectoryItem {
  id: number;
  title: string;
  /** A short fact at the end of the row, for example the hourly price. */
  detail?: string;
  to: string;
}

interface DirectoryListProps {
  /** The id prefix of the controls, for example clients. */
  idPrefix: string;
  /** The accessible name of the list area, for example Asiakaslista. */
  label: string;
  newLabel: string;
  searchLabel: string;
  /** For example Asiakkaita, shown before the number of rows. */
  countLabel: string;
  emptyText: string;
  icon: LucideIcon;
  items: DirectoryItem[];
  selectedId: number | null;
  query: string;
  filter: DirectoryFilter;
  onNew: () => void;
  onQueryChange: (query: string) => void;
  onFilterChange: (filter: DirectoryFilter) => void;
  /** False while the data source keeps no archived records: the archived choice is not shown. */
  hasArchive?: boolean;
}

/** The browsable list of a register: the add button, the search, the active or archived list. */
export function DirectoryList({
  idPrefix,
  label,
  newLabel,
  searchLabel,
  countLabel,
  emptyText,
  icon: Icon,
  items,
  selectedId,
  query,
  filter,
  onNew,
  onQueryChange,
  onFilterChange,
  hasArchive = true,
}: DirectoryListProps) {
  let rows;
  if (items.length === 0) {
    rows = <p className="directory-list__empty">{emptyText}</p>;
  } else {
    rows = (
      <ul className="directory-list__rows">
        {items.map((item) => {
          const classes = ['directory-list__row'];
          let current: 'page' | undefined;
          if (item.id === selectedId) {
            classes.push('directory-list__row--selected');
            current = 'page';
          }
          let detail = null;
          if (item.detail) {
            detail = <span className="directory-list__detail">{item.detail}</span>;
          }
          return (
            <li key={item.id}>
              <Link className={classes.join(' ')} to={item.to} aria-current={current}>
                <Icon className="directory-list__icon" aria-hidden="true" />
                <span className="directory-list__title">{item.title}</span>
                {detail}
              </Link>
            </li>
          );
        })}
      </ul>
    );
  }

  return (
    <Card as="div" className="directory-list">
      <DirectoryTools
        idPrefix={idPrefix}
        newLabel={newLabel}
        searchLabel={searchLabel}
        countLabel={countLabel}
        count={items.length}
        query={query}
        filter={filter}
        onNew={onNew}
        onQueryChange={onQueryChange}
        onFilterChange={onFilterChange}
        hasArchive={hasArchive}
      />
      <nav aria-label={label}>{rows}</nav>
    </Card>
  );
}

interface DirectoryToolsProps {
  idPrefix: string;
  newLabel: string;
  searchLabel: string;
  countLabel: string;
  count: number;
  query: string;
  filter: DirectoryFilter;
  onNew: () => void;
  onQueryChange: (query: string) => void;
  onFilterChange: (filter: DirectoryFilter) => void;
  /** False while the data source keeps no archived records: the archived choice is not shown. */
  hasArchive?: boolean;
}

/** The add button, the search, the number of rows and the active or archived choice of a register. */
export function DirectoryTools({
  idPrefix,
  newLabel,
  searchLabel,
  countLabel,
  count,
  query,
  filter,
  onNew,
  onQueryChange,
  onFilterChange,
  hasArchive = true,
}: DirectoryToolsProps) {
  function changeFilter(value: string) {
    if (value === 'archived') {
      onFilterChange('archived');
    } else {
      onFilterChange('active');
    }
  }

  let filterChoice = null;
  if (hasArchive) {
    filterChoice = (
      <>
        <label className="sr-only" htmlFor={`${idPrefix}-filter`}>
          Näytä
        </label>
        <select
          id={`${idPrefix}-filter`}
          className="visit-control directory-list__filter"
          value={filter}
          onChange={(event) => changeFilter(event.target.value)}
        >
          <option value="active">Aktiiviset</option>
          <option value="archived">Arkistoidut</option>
        </select>
      </>
    );
  }

  return (
    <div className="directory-list__tools">
      <Button variant="brand" icon={Plus} className="directory-list__new" onClick={onNew}>
        {newLabel}
      </Button>
      <SearchField id={`${idPrefix}-search`} label={searchLabel} value={query} onChange={onQueryChange} />
      <div className="directory-list__summary">
        <span aria-live="polite">
          {countLabel}: {count}
        </span>
        {filterChoice}
      </div>
    </div>
  );
}
