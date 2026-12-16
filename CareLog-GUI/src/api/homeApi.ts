// HTTP implementation of the home gateway. It is connected once authentication
// provides a session and the selected organization.
import { buildHomeData } from '../features/home/homeDisplay';
import type { HomePeriodFigures, HomeVisitItem } from '../features/home/homeDisplay';
import type { HomeGateway } from '../features/home/homeGateway';
import type { ReportFigures } from '../features/reports/reportGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import { addDays, dateInVisitZone, isCalendarDate, timeInVisitZone } from '../features/visits/visitTime';
import { asRows, createOrganizationRequests, isValidId } from './organizationRequests';
import type { OrganizationRequests } from './organizationRequests';
import { loadSummary } from './reportApi';
import { createHttpAliasClientGateway } from './aliasClientApi';

/** How many planned visits the home page lists. */
const UPCOMING_LIMIT = 3;
/** How far ahead the planned visits are looked for, in days after today. */
const UPCOMING_DAYS = 30;

function toPeriodFigures(figures: ReportFigures): HomePeriodFigures {
  let expensesCents: number | null = null;
  if (figures.expenses.kind === 'known') {
    expensesCents = figures.expenses.totalCents;
  }
  return {
    completedVisitCount: figures.completedVisitCount,
    plannedVisitCount: figures.plannedVisitCount,
    tripCount: figures.completedVisitCount - figures.completedVisitsWithoutDistance,
    distanceHundredths: figures.distanceHundredths,
    completedMinutes: figures.completedMinutes,
    serviceValueCents: figures.serviceValueCents,
    expensesCents,
  };
}

type ClientNamesLoader = () => Promise<Map<number, string>>;

/** Names by id. Only the id and the name are kept; contact details are dropped here. */
async function loadBusinessClientNames(requests: OrganizationRequests): Promise<Map<number, string>> {
  const clients = new Map<number, string>();
  for (const row of asRows(await requests.read<unknown>('/v1/clients'))) {
    if (!isValidId(row.id) || typeof row.first_name !== 'string' || typeof row.last_name !== 'string') {
      throw new VisitGatewayError('unavailable');
    }
    clients.set(row.id, `${row.first_name} ${row.last_name}`);
  }
  return clients;
}

async function loadAliasClientNames(organizationId: number): Promise<Map<number, string>> {
  const clients = new Map<number, string>();
  const aliasClients = await createHttpAliasClientGateway(organizationId).loadClients();
  for (const client of aliasClients) {
    if (!isValidId(client.id) || typeof client.nickname !== 'string' || typeof client.archived !== 'boolean') {
      throw new VisitGatewayError('unavailable');
    }
    if (!client.archived) {
      clients.set(client.id, client.nickname);
    }
  }
  return clients;
}

async function loadNames(requests: OrganizationRequests, loadClientNames: ClientNamesLoader): Promise<{
  clients: Map<number, string>;
  services: Map<number, string>;
}> {
  const clients = await loadClientNames();
  const services = new Map<number, string>();
  for (const row of asRows(await requests.read<unknown>('/v1/services'))) {
    if (!isValidId(row.id) || typeof row.name !== 'string') {
      throw new VisitGatewayError('unavailable');
    }
    services.set(row.id, row.name);
  }
  return { clients, services };
}

function nameOf(names: Map<number, string>, id: number, unknownText: string): string {
  const name = names.get(id);
  if (name === undefined) {
    // An archived client or service is not listed, so its name is not known here.
    return unknownText;
  }
  return name;
}

function optionalDate(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== 'string' || !isCalendarDate(value)) {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
function createHomeGateway(organizationId: number, now: () => Date, loadClientNames: ClientNamesLoader): HomeGateway {
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,

    async load() {
      const today = dateInVisitZone(now());
      const dayFigures = await loadSummary(requests, `period=day&anchor=${today}`);
      const weekFigures = await loadSummary(requests, `period=week&anchor=${today}`);

      const search = new URLSearchParams();
      search.set('status', 'planned');
      search.set('start_date', today);
      search.set('end_date', addDays(today, UPCOMING_DAYS));
      search.set('sort', 'oldest');
      search.set('limit', String(UPCOMING_LIMIT));
      const rows = asRows(await requests.read<unknown>(`/v1/visits?${search.toString()}`));
      const names = await loadNames(requests, loadClientNames);

      const visits: HomeVisitItem[] = [];
      for (const row of rows) {
        if (!isValidId(row.id) || !isValidId(row.client_id) || !isValidId(row.service_id)) {
          throw new VisitGatewayError('unavailable');
        }
        let time = '';
        if (row.planned_at !== null && row.planned_at !== undefined) {
          const instant = new Date(String(row.planned_at));
          if (typeof row.planned_at !== 'string' || Number.isNaN(instant.getTime())) {
            throw new VisitGatewayError('unavailable');
          }
          time = timeInVisitZone(instant);
        }
        visits.push({
          id: row.id,
          day: optionalDate(row.visit_date),
          plannedWeek: optionalDate(row.planned_week),
          time,
          serviceName: nameOf(names.services, row.service_id, 'Tuntematon palvelu'),
          clientName: nameOf(names.clients, row.client_id, 'Tuntematon asiakas'),
        });
      }

      return buildHomeData(toPeriodFigures(dayFigures), toPeriodFigures(weekFigures), visits, today);
    },
  };
}

/** Business profile gateway retained for later Business profile activation. */
export function createHttpHomeGateway(organizationId: number, now: () => Date = () => new Date()): HomeGateway {
  const requests = createOrganizationRequests(organizationId);
  return createHomeGateway(organizationId, now, () => loadBusinessClientNames(requests));
}

/** Alias profile gateway used by Sujuvast 1.0. */
export function createHttpAliasHomeGateway(organizationId: number, now: () => Date = () => new Date()): HomeGateway {
  return createHomeGateway(organizationId, now, () => loadAliasClientNames(organizationId));
}
