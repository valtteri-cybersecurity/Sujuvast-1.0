import type { ReactNode } from 'react';

interface FormGridProps {
  /** The number of columns on a wide screen. A compact screen always shows one column. */
  columns?: 2 | 3;
  className?: string;
  children: ReactNode;
}

/** Places form parts in columns on a wide screen and one below the other on a compact screen. */
export function FormGrid({ columns = 2, className = '', children }: FormGridProps) {
  const classes = ['form-grid', `form-grid--${columns}`];
  if (className) {
    classes.push(className);
  }
  return <div className={classes.join(' ')}>{children}</div>;
}
