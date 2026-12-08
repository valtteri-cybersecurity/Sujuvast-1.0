import { AlertCircle, Info, LoaderCircle, X } from 'lucide-react';

interface StatusBannerProps {
  message: string;
  variant?: 'info' | 'error' | 'loading';
  onDismiss?: () => void;
}

export function StatusBanner({ message, variant = 'info', onDismiss }: StatusBannerProps) {
  const classes = ['status-banner', `status-banner--${variant}`];
  let Icon = Info;
  let role = 'status';
  if (variant === 'error') {
    Icon = AlertCircle;
    role = 'alert';
  }
  if (variant === 'loading') {
    Icon = LoaderCircle;
  }

  let dismissButton = null;
  if (onDismiss) {
    dismissButton = (
      <button type="button" className="status-banner__dismiss" onClick={onDismiss} aria-label="Sulje ilmoitus">
        <X aria-hidden="true" />
      </button>
    );
  }

  return (
    <div className={classes.join(' ')} role={role} aria-live="polite">
      <Icon className="status-banner__icon" aria-hidden="true" />
      <p>{message}</p>
      {dismissButton}
    </div>
  );
}
