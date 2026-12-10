import { Search } from 'lucide-react';

interface SearchFieldProps {
  id: string;
  /** Read by screen readers and shown as the example text of the empty field. */
  label: string;
  value: string;
  onChange: (value: string) => void;
}

/** A search box that filters a list as the user types. */
export function SearchField({ id, label, value, onChange }: SearchFieldProps) {
  return (
    <div className="search-field">
      <label className="sr-only" htmlFor={id}>
        {label}
      </label>
      <Search className="search-field__icon" aria-hidden="true" />
      <input
        id={id}
        className="visit-control search-field__input"
        type="search"
        autoComplete="off"
        placeholder={`${label}…`}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}
