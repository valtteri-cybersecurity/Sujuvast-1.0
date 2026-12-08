import type { InputHTMLAttributes } from 'react';
import type { LucideIcon } from 'lucide-react';

interface TextInputProps extends InputHTMLAttributes<HTMLInputElement> {
  icon: LucideIcon;
  mobileIcon?: LucideIcon;
  invalid?: boolean;
  describedBy?: string;
}

export function TextInput({
  icon: Icon,
  mobileIcon: MobileIcon,
  invalid = false,
  describedBy,
  className = '',
  ...inputProps
}: TextInputProps) {
  const classes = ['text-input-shell'];
  if (invalid) {
    classes.push('text-input-shell--error');
  }
  if (className) {
    classes.push(className);
  }

  const desktopIconClasses = ['text-input-shell__icon'];
  let mobileIconElement = null;
  if (MobileIcon) {
    desktopIconClasses.push('text-input-shell__icon--desktop-with-mobile');
    mobileIconElement = (
      <MobileIcon className="text-input-shell__icon text-input-shell__icon--mobile" aria-hidden="true" />
    );
  }

  return (
    <div className={classes.join(' ')}>
      <Icon className={desktopIconClasses.join(' ')} aria-hidden="true" />
      {mobileIconElement}
      <span className="text-input-shell__divider" aria-hidden="true" />
      <input
        className="text-input-shell__input"
        aria-invalid={invalid}
        aria-describedby={describedBy}
        {...inputProps}
      />
    </div>
  );
}
