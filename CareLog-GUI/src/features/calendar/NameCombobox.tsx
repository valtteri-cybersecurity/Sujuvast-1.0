import { useState } from 'react';
import type { KeyboardEvent } from 'react';
import { ChevronDown, Search, X } from 'lucide-react';
import type { CalendarName } from '../../types/visitRecord';
import { filterNames, findName, sortNames } from './calendarRules';

interface NameComboboxProps {
  id: string;
  label: string;
  /** The example text of the empty field, for example Hae asiakasta… */
  placeholder: string;
  /** The first choice, which removes the criterion, for example Kaikki asiakkaat. */
  allLabel: string;
  names: CalendarName[];
  selectedId: number | null;
  onSelect: (id: number | null) => void;
}

interface Choice {
  id: number | null;
  name: string;
  archived: boolean;
}

/**
 * A text field that filters a list of names as the user types; a name is chosen by a click or
 * with the arrow keys and Enter. Archived names are listed too and marked, so that their
 * history can be found.
 */
export function NameCombobox({ id, label, placeholder, allLabel, names, selectedId, onSelect }: NameComboboxProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [isTyping, setIsTyping] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const listId = `${id}-list`;
  let selected: CalendarName | null = null;
  if (selectedId !== null) {
    selected = findName(names, selectedId);
  }

  let filter = '';
  if (isTyping) {
    filter = query;
  }
  const choices: Choice[] = [{ id: null, name: allLabel, archived: false }];
  for (const name of filterNames(sortNames(names), filter)) {
    choices.push(name);
  }

  let shownText = '';
  if (isTyping) {
    shownText = query;
  } else if (selected) {
    shownText = selected.name;
  }

  function close() {
    setIsOpen(false);
    setIsTyping(false);
    setQuery('');
  }

  function choose(choice: Choice) {
    close();
    onSelect(choice.id);
  }

  function open() {
    setIsOpen(true);
    setActiveIndex(0);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (!isOpen) {
        open();
        return;
      }
      setActiveIndex(Math.min(activeIndex + 1, choices.length - 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveIndex(Math.max(activeIndex - 1, 0));
    } else if (event.key === 'Enter') {
      if (isOpen && choices[activeIndex]) {
        event.preventDefault();
        choose(choices[activeIndex]);
      }
    } else if (event.key === 'Escape') {
      if (isOpen) {
        event.preventDefault();
        event.stopPropagation();
        close();
      }
    }
  }

  let activeDescendant: string | undefined;
  if (isOpen && choices[activeIndex]) {
    activeDescendant = `${id}-option-${activeIndex}`;
  }

  let clearButton = null;
  if (selected) {
    clearButton = (
      <button
        type="button"
        className="name-combobox__clear"
        aria-label={`Tyhjennä: ${label}`}
        onClick={() => onSelect(null)}
      >
        <X aria-hidden="true" />
      </button>
    );
  }

  let emptyText = null;
  if (choices.length === 1 && filter.trim()) {
    emptyText = <li className="name-combobox__empty">Ei osumia.</li>;
  }

  return (
    <div className="name-combobox">
      <label className="calendar-field__label" htmlFor={id}>
        {label}
      </label>
      <div className="name-combobox__control">
        <Search className="name-combobox__icon" aria-hidden="true" />
        <input
          id={id}
          className="visit-control name-combobox__input"
          type="text"
          role="combobox"
          autoComplete="off"
          aria-autocomplete="list"
          aria-expanded={isOpen}
          aria-controls={listId}
          aria-activedescendant={activeDescendant}
          placeholder={placeholder}
          value={shownText}
          onFocus={open}
          onClick={open}
          onBlur={close}
          onKeyDown={handleKeyDown}
          onChange={(event) => {
            setQuery(event.target.value);
            setIsTyping(true);
            setIsOpen(true);
            setActiveIndex(0);
          }}
        />
        {clearButton}
        <ChevronDown className="name-combobox__chevron" aria-hidden="true" />
      </div>
      {/* The focus stays in the field: a scrolling list must not become a Tab stop that closes itself. */}
      <ul id={listId} className="name-combobox__list" role="listbox" aria-label={label} hidden={!isOpen} tabIndex={-1}>
        {choices.map((choice, index) => {
          let mark = null;
          if (choice.archived) {
            mark = <span className="name-combobox__archived">arkistoitu</span>;
          }
          const isSelected = choice.id === selectedId;
          const classes = ['name-combobox__option'];
          if (index === activeIndex) {
            classes.push('name-combobox__option--active');
          }
          return (
            <li
              key={String(choice.id)}
              id={`${id}-option-${index}`}
              className={classes.join(' ')}
              role="option"
              aria-selected={isSelected}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(choice)}
            >
              <span>{choice.name}</span>
              {mark}
            </li>
          );
        })}
        {emptyText}
      </ul>
    </div>
  );
}
