// Used for both customer and service selection.
interface SelectFieldProps {
  id: string;
  label: string;
  placeholder: string;
  value: string;
  options: { id: number; name: string }[];
  error?: string;
  onChange: (value: string) => void;
}

export function SelectField({ id, label, placeholder, value, options, error, onChange }: SelectFieldProps) {
  const errorId = `${id}-error`;
  let describedBy: string | undefined;
  let errorMessage = null;
  if (error) {
    describedBy = errorId;
    errorMessage = (
      <p className="form-field__error" id={errorId} role="alert">
        {error}
      </p>
    );
  }

  return (
    <div className="form-field">
      <label className="sr-only" htmlFor={id}>
        {label}
      </label>
      <select
        id={id}
        className="visit-control"
        value={value}
        required
        aria-invalid={Boolean(error)}
        aria-describedby={describedBy}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">{placeholder}</option>
        {options.map((option) => (
          <option key={option.id} value={String(option.id)}>
            {option.name}
          </option>
        ))}
      </select>
      {errorMessage}
    </div>
  );
}
