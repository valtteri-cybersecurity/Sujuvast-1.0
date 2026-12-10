import type { LucideIcon } from 'lucide-react';

export interface NavigationItem {
  id: string;
  label: string;
  icon: LucideIcon;
  implemented: boolean;
  path?: string;
  action?: 'logout';
}

/** Asks before the user leaves a page with unsaved changes; proceed leaves the page. */
export type LeaveGuard = (proceed: () => void) => void;

export interface LayoutOutletContext {
  notify: (message: string) => void;
  /** A page with unsaved changes sets a guard, which the app navigation asks before leaving. */
  setLeaveGuard?: (guard: LeaveGuard | null) => void;
}
