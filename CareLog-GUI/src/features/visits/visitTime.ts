// The backend reads a visit's calendar day in this zone, whatever zone the browser uses.
export const VISIT_TIME_ZONE = 'Europe/Helsinki';

const MINUTE_MS = 60000;

function isDigits(value: string): boolean {
  if (value.length === 0) {
    return false;
  }
  for (const character of value) {
    if (character < '0' || character > '9') {
      return false;
    }
  }
  return true;
}

function pad(value: number): string {
  return String(value).padStart(2, '0');
}

/** Accepts 9, 09, 930, 0930, 9:30 and 9.30. Returns minutes after midnight, or null. */
export function parseTime(value: string): number | null {
  const text = value.trim().replace('.', ':');
  let hourText = '';
  let minuteText = '';
  const parts = text.split(':');
  if (parts.length === 2) {
    hourText = parts[0];
    minuteText = parts[1];
    if (minuteText.length !== 2) {
      return null;
    }
  } else if (parts.length === 1 && text.length <= 2) {
    hourText = text;
    minuteText = '00';
  } else if (parts.length === 1 && text.length <= 4) {
    hourText = text.slice(0, -2);
    minuteText = text.slice(-2);
  } else {
    return null;
  }

  if (!isDigits(hourText) || !isDigits(minuteText) || hourText.length > 2) {
    return null;
  }
  const hours = Number(hourText);
  const minutes = Number(minuteText);
  if (hours > 23 || minutes > 59) {
    return null;
  }
  return hours * 60 + minutes;
}

export function formatTime(totalMinutes: number): string {
  return `${pad(Math.floor(totalMinutes / 60))}:${pad(totalMinutes % 60)}`;
}

function zonedParts(instant: number): Record<string, string> {
  const formatter = new Intl.DateTimeFormat('en-GB', {
    timeZone: VISIT_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  });
  const parts: Record<string, string> = {};
  for (const part of formatter.formatToParts(new Date(instant))) {
    parts[part.type] = part.value;
  }
  return parts;
}

function zoneOffset(instant: number): number {
  const parts = zonedParts(instant);
  const wallClock = Date.UTC(
    Number(parts.year),
    Number(parts.month) - 1,
    Number(parts.day),
    Number(parts.hour),
    Number(parts.minute),
  );
  return wallClock - Math.floor(instant / MINUTE_MS) * MINUTE_MS;
}

export function dateInVisitZone(now: Date): string {
  const parts = zonedParts(now.getTime());
  return `${parts.year}-${parts.month}-${parts.day}`;
}

/** The wall-clock time of an instant in the visit zone, for example 09:30. */
export function timeInVisitZone(instant: Date): string {
  const parts = zonedParts(instant.getTime());
  return `${parts.hour}:${parts.minute}`;
}

/** True only for a real calendar day written as YYYY-MM-DD. */
export function isCalendarDate(value: string): boolean {
  const parts = value.split('-');
  if (parts.length !== 3 || parts[0].length !== 4 || parts[1].length !== 2 || parts[2].length !== 2) {
    return false;
  }
  if (!isDigits(parts[0]) || !isDigits(parts[1]) || !isDigits(parts[2]) || Number(parts[0]) < 1900) {
    return false;
  }
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

export function addDays(date: string, days: number): string {
  const moved = new Date(`${date}T00:00:00Z`);
  moved.setUTCDate(moved.getUTCDate() + days);
  return moved.toISOString().slice(0, 10);
}

/** How many days the second YYYY-MM-DD date is after the first; negative when it is before. */
export function daysBetween(from: string, to: string): number {
  const start = Date.parse(`${from}T00:00:00Z`);
  const end = Date.parse(`${to}T00:00:00Z`);
  return Math.round((end - start) / 86400000);
}

/**
 * Converts a local day and time to a UTC instant. Returns null for a time that
 * does not exist because the clocks move forward over it. A time that occurs twice
 * in the autumn resolves to the later occurrence (standard time).
 */
export function toInstant(date: string, minutes: number): Date | null {
  const wallClock = new Date(`${date}T${formatTime(minutes)}:00Z`).getTime();
  const firstGuess = wallClock - zoneOffset(wallClock);
  const instant = wallClock - zoneOffset(firstGuess);

  const parts = zonedParts(instant);
  const shownDate = `${parts.year}-${parts.month}-${parts.day}`;
  const shownTime = `${parts.hour}:${parts.minute}`;
  if (shownDate !== date || shownTime !== formatTime(minutes)) {
    return null;
  }
  return new Date(instant);
}
