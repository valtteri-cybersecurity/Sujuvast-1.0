import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

interface FormSectionProps {
  title: string;
  icon: LucideIcon;
  className?: string;
  children: ReactNode;
}

/** One titled part of a form: a heading with its icon, then the fields of the part. */
export function FormSection({ title, icon: Icon, className = '', children }: FormSectionProps) {
  return (
    <section className={`form-section ${className}`.trim()}>
      <h2 className="form-section__title">
        <Icon aria-hidden="true" />
        {title}
      </h2>
      {children}
    </section>
  );
}
