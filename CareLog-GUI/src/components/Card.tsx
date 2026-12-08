import type { ReactNode } from 'react';

interface CardProps {
  children: ReactNode;
  className?: string;
  labelledBy?: string;
}

export function Card({ children, className = '', labelledBy }: CardProps) {
  return (
    <section className={`card ${className}`.trim()} aria-labelledby={labelledBy}>
      {children}
    </section>
  );
}
