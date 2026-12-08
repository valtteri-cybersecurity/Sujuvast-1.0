import type { LucideIcon } from 'lucide-react';

export interface SummaryMetric {
  id: string;
  label: string;
  value: string;
  icon: LucideIcon;
}

export interface SummaryCardData {
  id: string;
  title: string;
  subtitle?: string;
  metrics: SummaryMetric[];
}

export interface UpcomingVisit {
  id: string;
  time: string;
  description: string;
  customerName: string;
}

export interface WeeklyMetric {
  id: string;
  label: string;
  value: string;
  icon?: LucideIcon;
}
