import { createContext } from 'react';
import type { ReactNode } from 'react';

/** The current message of the layout. The page container shows it below the page header. */
export const LayoutNoticeContext = createContext<ReactNode>(null);
