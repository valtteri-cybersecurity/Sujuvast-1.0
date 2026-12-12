// Wording that depends on the industry of the organization. The industry will be chosen at
// organization onboarding; until then the installation uses one fixed industry.

export type Industry = 'kotiapu' | 'general';

/** The industry whose wording the application uses. */
export const ACTIVE_INDUSTRY: Industry = 'kotiapu';

/** The name of the visits and calendar section in the navigation and as its page title. */
export const visitsSectionLabels: Record<Industry, string> = {
  kotiapu: 'Käynnit',
  general: 'Kalenteri',
};

export function visitsSectionLabel(industry: Industry = ACTIVE_INDUSTRY): string {
  return visitsSectionLabels[industry];
}
