import { Plus } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Button } from '../../components/Button';
import { SearchField } from '../../components/SearchField';

export interface RouteListItem {
  key: string;
  title: string;
  /** A second line, for example the official name and the address of a place. */
  subtitle?: string;
  /** A short fact at the end of the row, for example 3 reittiä or 13,5 km. */
  detail?: string;
  /** A small mark below the title, for example the client of a place. */
  chip?: string;
  icon: LucideIcon;
  to: string;
}

interface RouteListProps {
  /** The id prefix of the controls, for example routes-client. */
  idPrefix: string;
  /** The accessible name of the list, for example Asiakkaat ja reitit. */
  label: string;
  newLabel: string;
  searchLabel: string;
  emptyText: string;
  items: RouteListItem[];
  selectedKey: string;
  query: string;
  onNew: () => void;
  onQueryChange: (query: string) => void;
}

/** The add button, the search and the rows of one tab of the route register. */
export function RouteList({
  idPrefix,
  label,
  newLabel,
  searchLabel,
  emptyText,
  items,
  selectedKey,
  query,
  onNew,
  onQueryChange,
}: RouteListProps) {
  let rows;
  if (items.length === 0) {
    rows = <p className="directory-list__empty">{emptyText}</p>;
  } else {
    rows = (
      <ul className="directory-list__rows">
        {items.map((item) => {
          const Icon = item.icon;
          const classes = ['directory-list__row', 'routes-list__row'];
          let current: 'page' | undefined;
          if (item.key === selectedKey) {
            classes.push('directory-list__row--selected');
            current = 'page';
          }
          let subtitle = null;
          if (item.subtitle) {
            subtitle = <span className="routes-list__subtitle">{item.subtitle}</span>;
          }
          let chip = null;
          if (item.chip) {
            chip = <span className="routes-chip">{item.chip}</span>;
          }
          let detail = null;
          if (item.detail) {
            detail = <span className="directory-list__detail routes-list__detail">{item.detail}</span>;
          }
          return (
            <li key={item.key}>
              <Link className={classes.join(' ')} to={item.to} aria-current={current}>
                <Icon className="directory-list__icon" aria-hidden="true" />
                <span className="directory-list__title routes-list__text">
                  <span>{item.title}</span>
                  {subtitle}
                  {chip}
                </span>
                {detail}
              </Link>
            </li>
          );
        })}
      </ul>
    );
  }

  return (
    <>
      <div className="directory-list__tools">
        <Button variant="brand" icon={Plus} className="directory-list__new" onClick={onNew}>
          {newLabel}
        </Button>
        <SearchField id={`${idPrefix}-search`} label={searchLabel} value={query} onChange={onQueryChange} />
        <p className="sr-only" aria-live="polite">
          {`Tuloksia: ${items.length}`}
        </p>
      </div>
      <nav aria-label={label}>{rows}</nav>
    </>
  );
}
