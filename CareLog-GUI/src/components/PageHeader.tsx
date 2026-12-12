import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import { GoldSwoop } from '../assets/decorations/GoldSwoop';

interface PageHeaderProps {
  title: string;
  icon?: LucideIcon;
  /** Optional page actions shown at the end of the header row. */
  children?: ReactNode;
}

/**
 * The title of a page. On a wide screen it shares the top row with the top bar; on a compact
 * screen the burgundy header names the app and the title stays available to screen readers.
 */
export function PageHeader({ title, icon: Icon, children }: PageHeaderProps) {
  let iconElement = null;
  if (Icon) {
    iconElement = <Icon className="page-header__icon" aria-hidden="true" />;
  }

  let actions = null;
  if (children) {
    actions = <div className="page-header__actions">{children}</div>;
  }

  return (
    <div className="page-header">
      {iconElement}
      <div className="page-header__text">
        <h1 className="page-header__title">{title}</h1>
        <GoldSwoop className="page-header__swoop" />
      </div>
      {actions}
    </div>
  );
}
