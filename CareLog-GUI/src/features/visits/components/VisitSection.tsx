import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

interface VisitSectionProps {
  title: string;
  icon: LucideIcon;
  className?: string;
  children: ReactNode;
}

export function VisitSection({ title, icon: Icon, className = '', children }: VisitSectionProps) {
  return (
    <section className={`visit-section ${className}`.trim()}>
      <h2 className="visit-section__title">
        <Icon aria-hidden="true" />
        {title}
      </h2>
      {children}
    </section>
  );
}
