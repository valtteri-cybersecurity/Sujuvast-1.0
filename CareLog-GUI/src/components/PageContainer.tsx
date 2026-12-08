import type { ReactNode } from 'react';

interface PageContainerProps {
  children: ReactNode;
  className?: string;
}

export function PageContainer({ children, className = '' }: PageContainerProps) {
  return (
    <main id="main-content" className={`page-container ${className}`.trim()} tabIndex={-1}>
      {children}
    </main>
  );
}
