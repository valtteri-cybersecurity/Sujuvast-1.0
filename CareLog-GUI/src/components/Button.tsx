import type { ButtonHTMLAttributes } from 'react';
import type { LucideIcon } from 'lucide-react';

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  /** brand: burgundy filled, for the main actions of the register views. */
  variant?: 'primary' | 'secondary' | 'utility' | 'brand';
  icon?: LucideIcon;
  trailingIcon?: LucideIcon;
  fullWidth?: boolean;
}

export function Button({
  children,
  variant = 'primary',
  icon: Icon,
  trailingIcon: TrailingIcon,
  fullWidth = false,
  className = '',
  type = 'button',
  ...buttonProps
}: ButtonProps) {
  const classes = ['button', `button--${variant}`];
  if (fullWidth) {
    classes.push('button--full-width');
  }
  if (className) {
    classes.push(className);
  }

  return (
    <button type={type} className={classes.join(' ')} {...buttonProps}>
      {Icon && <Icon className="button__icon" aria-hidden="true" />}
      <span className="button__label">{children}</span>
      {TrailingIcon && <TrailingIcon className="button__trailing-icon" aria-hidden="true" />}
    </button>
  );
}
