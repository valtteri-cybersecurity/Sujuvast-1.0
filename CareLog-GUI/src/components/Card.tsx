import type { ReactNode } from 'react';

interface CardProps {
  children: ReactNode;
  className?: string;
  labelledBy?: string;
  /** A labelled section by default; a plain container when the card holds a whole form. */
  as?: 'section' | 'div';
  /** The shared inner spacing of a content card. */
  padded?: boolean;
}

/** The shared content card: one border, radius, surface and shadow for every page. */
export function Card({ children, className = '', labelledBy, as = 'section', padded = false }: CardProps) {
  const classes = ['card'];
  if (padded) {
    classes.push('card--padded');
  }
  if (className) {
    classes.push(className);
  }

  if (as === 'div') {
    return <div className={classes.join(' ')}>{children}</div>;
  }

  return (
    <section className={classes.join(' ')} aria-labelledby={labelledBy}>
      {children}
    </section>
  );
}
