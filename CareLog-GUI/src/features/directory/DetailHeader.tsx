import type { ReactNode } from 'react';
import { ChevronLeft } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Link } from 'react-router-dom';

interface DetailHeaderProps {
  icon: LucideIcon;
  title: string;
  /** Shown beside the title of an archived record. */
  archived?: boolean;
  /** The way back to the list on a compact screen, where the list is not beside the record. */
  back?: { to: string; label: string } | null;
  /** The actions at the end of the row. */
  actions?: ReactNode;
  /** A panel below the row, for example the opened additional options. */
  children?: ReactNode;
}

/** The title row of a record or a form in the detail area of a register. */
export function DetailHeader({ icon: Icon, title, archived = false, back = null, actions = null, children }: DetailHeaderProps) {
  let backLink = null;
  if (back) {
    backLink = (
      <Link className="directory-back" to={back.to}>
        <ChevronLeft aria-hidden="true" />
        {back.label}
      </Link>
    );
  }

  let state = null;
  if (archived) {
    state = <span className="directory-detail__state">Arkistoitu</span>;
  }

  let actionArea = null;
  if (actions) {
    actionArea = <div className="directory-detail__actions">{actions}</div>;
  }

  return (
    <div className="directory-detail__header">
      {backLink}
      <div className="directory-detail__heading">
        <span className="directory-detail__avatar" aria-hidden="true">
          <Icon />
        </span>
        <h2 className="directory-detail__title">{title}</h2>
        {state}
        {actionArea}
      </div>
      {children}
    </div>
  );
}
