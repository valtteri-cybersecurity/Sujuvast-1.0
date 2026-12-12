import { useContext } from 'react';
import type { ReactNode } from 'react';
import { LayoutNoticeContext } from '../layouts/LayoutNoticeContext';

interface PageContainerProps {
  children: ReactNode;
  /**
   * compact: a simple, narrow view; standard: work views and forms; wide: calendars, tables,
   * reports, maps and other large work views.
   */
  width?: 'compact' | 'standard' | 'wide';
  /** The page header. On a wide screen it shares the top row with the top bar. */
  header?: ReactNode;
  className?: string;
}

/**
 * The responsive content area of every page inside the app shell. It sets the content width and
 * shows the layout's message below the header, so a page never sets its own frame.
 */
export function PageContainer({ children, width = 'standard', header = null, className = '' }: PageContainerProps) {
  const notice = useContext(LayoutNoticeContext);
  const classes = ['page-container', `page-container--${width}`];
  if (header) {
    classes.push('page-container--with-header');
  }
  if (className) {
    classes.push(className);
  }

  return (
    <div className={classes.join(' ')}>
      {header}
      {notice}
      {children}
    </div>
  );
}
