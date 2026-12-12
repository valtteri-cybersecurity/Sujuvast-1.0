import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

interface DetailSectionProps {
  id: string;
  title: string;
  icon: LucideIcon;
  className?: string;
  children: ReactNode;
}

/** One titled card of read-only details in the detail area of a register. */
export function DetailSection({ id, title, icon: Icon, className = '', children }: DetailSectionProps) {
  return (
    <section className={`directory-section ${className}`.trim()} aria-labelledby={id}>
      <h3 className="directory-section__title" id={id}>
        <Icon aria-hidden="true" />
        {title}
      </h3>
      <div className="directory-section__body">{children}</div>
    </section>
  );
}
