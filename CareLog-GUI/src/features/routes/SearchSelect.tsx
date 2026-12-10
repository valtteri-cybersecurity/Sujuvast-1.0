import { useState } from 'react';
import type { KeyboardEvent } from 'react';
import { ChevronDown, Search } from 'lucide-react';
import { matchesSearch } from '../directory/directoryRules';
import type { PlaceChoice } from './routeRegisterRules';

interface SearchSelectProps {
  id: string;
  label: string;
  /** Hides the visible label, for example in a numbered list that names each row itself. */
  hideLabel?: boolean;
  value: string;
  choices: PlaceChoice[];
  /** A first choice that clears the value, for example Yleinen kohde. None when empty. */
  emptyLabel?: string;
  placeholder: string;
  error?: string;
  disabled?: boolean;
  onChange: (value: string) => void;
}

/**
 * A text field that filters its choices as the user types; a choice is made by a click or with
 * the arrow keys and Enter, and Escape closes the list. Only the listed choices can be chosen.
 */
export function SearchSelect({
  id,
  label,
  hideLabel = false,
  value,
  choices,
  emptyLabel = '',
  placeholder,
  error,
  disabled = false,
  onChange,
}: SearchSelectProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [isTyping, setIsTyping] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const listId = `${id}-list`;

  let selectedLabel = '';
  for (const choice of choices) {
    if (choice.value === value) {
      selectedLabel = choice.label;
    }
  }

  const shown: PlaceChoice[] = [];
  if (emptyLabel) {
    shown.push({ value: '', label: emptyLabel, detail: '' });
  }
  for (const choice of choices) {
    if (!isTyping || matchesSearch([choice.label, choice.detail], query)) {
      shown.push(choice);
    }
  }

  let shownText = selectedLabel;
  if (isTyping) {
    shownText = query;
  }

  function close() {
    setIsOpen(false);
    setIsTyping(false);
    setQuery('');
  }

  function open() {
    if (disabled) {
      return;
    }
    setIsOpen(true);
    setActiveIndex(0);
  }

  function choose(choice: PlaceChoice) {
    close();
    onChange(choice.value);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (!isOpen) {
        open();
        return;
      }
      setActiveIndex(Math.min(activeIndex + 1, shown.length - 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveIndex(Math.max(activeIndex - 1, 0));
    } else if (event.key === 'Enter') {
      // Enter chooses instead of saving the form.
      event.preventDefault();
      if (isOpen && shown[activeIndex]) {
        choose(shown[activeIndex]);
      }
    } else if (event.key === 'Escape' && isOpen) {
      event.preventDefault();
      event.stopPropagation();
      close();
    }
  }

  function handleTyping(text: string) {
    setQuery(text);
    setIsTyping(true);
    setIsOpen(true);
    setActiveIndex(0);
  }

  let activeDescendant: string | undefined;
  if (isOpen && shown[activeIndex]) {
    activeDescendant = `${id}-option-${activeIndex}`;
  }

  const describedIds: string[] = [];
  let errorMessage = null;
  if (error) {
    describedIds.push(`${id}-error`);
    errorMessage = (
      <p className="form-field__error" id={`${id}-error`} role="alert">
        {error}
      </p>
    );
  }
  let describedBy: string | undefined;
  if (describedIds.length > 0) {
    describedBy = describedIds.join(' ');
  }

  let emptyText = null;
  if (shown.length === 0) {
    emptyText = <li className="name-combobox__empty">Ei osumia.</li>;
  }

  let labelClass = 'form-field__label';
  if (hideLabel) {
    labelClass = 'sr-only';
  }

  return (
    <div className="form-field routes-select">
      <label className={labelClass} htmlFor={id}>
        {label}
      </label>
      <div className="name-combobox">
        <div className="name-combobox__control">
          <Search className="name-combobox__icon" aria-hidden="true" />
          <input
            id={id}
            className="visit-control name-combobox__input routes-select__input"
            type="text"
            role="combobox"
            autoComplete="off"
            aria-autocomplete="list"
            aria-expanded={isOpen}
            aria-controls={listId}
            aria-activedescendant={activeDescendant}
            aria-invalid={Boolean(error)}
            aria-describedby={describedBy}
            placeholder={placeholder}
            value={shownText}
            disabled={disabled}
            onFocus={open}
            onClick={open}
            onBlur={close}
            onKeyDown={handleKeyDown}
            onChange={(event) => handleTyping(event.target.value)}
          />
          <ChevronDown className="name-combobox__chevron" aria-hidden="true" />
        </div>
        <ul id={listId} className="name-combobox__list" role="listbox" aria-label={label} hidden={!isOpen}>
          {shown.map((choice, index) => {
            const classes = ['name-combobox__option'];
            if (index === activeIndex) {
              classes.push('name-combobox__option--active');
            }
            // The name read out joins the detail with a comma, for example Posti, Esimerkkiposti.
            let detail = null;
            let spokenName: string | undefined;
            if (choice.detail) {
              detail = <span className="routes-select__detail">{choice.detail}</span>;
              spokenName = `${choice.label}, ${choice.detail}`;
            }
            return (
              <li
                key={`${choice.value}-${index}`}
                id={`${id}-option-${index}`}
                className={classes.join(' ')}
                role="option"
                aria-selected={choice.value === value}
                aria-label={spokenName}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(choice)}
              >
                <span>{choice.label}</span>
                {detail}
              </li>
            );
          })}
          {emptyText}
        </ul>
      </div>
      {errorMessage}
    </div>
  );
}
