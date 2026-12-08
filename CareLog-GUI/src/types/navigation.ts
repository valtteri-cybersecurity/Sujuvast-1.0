import type { LucideIcon } from 'lucide-react';

export interface NavigationItem {
  id: string;
  label: string;
  icon: LucideIcon;
  implemented: boolean;
  path?: string;
  action?: 'logout';
}

export interface LayoutOutletContext {
  notify: (message: string) => void;
}
