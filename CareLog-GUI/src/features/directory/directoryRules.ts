// Rules shared by the client and service views.
import { errorKindOf } from '../visits/visitGateway';

/** Which records a list shows. */
export type DirectoryFilter = 'active' | 'archived';

/** True when one of the texts contains the search text, ignoring case. An empty search matches all. */
export function matchesSearch(texts: (string | null)[], query: string): boolean {
  const wanted = query.trim().toLocaleLowerCase('fi-FI');
  if (!wanted) {
    return true;
  }
  for (const text of texts) {
    if (text && text.toLocaleLowerCase('fi-FI').includes(wanted)) {
      return true;
    }
  }
  return false;
}

/** True when the record belongs to the chosen list. */
export function matchesFilter(archived: boolean, filter: DirectoryFilter): boolean {
  if (filter === 'archived') {
    return archived;
  }
  return !archived;
}

/** A trimmed text, or null when nothing was typed. The backend stores an empty field as null. */
export function optionalText(value: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) {
    return null;
  }
  return trimmed;
}

/** The length in characters as the backend counts it, so that a surrogate pair counts once. */
export function characterCount(value: string): number {
  return Array.from(value).length;
}

/** The backend rejects a null character in any text, so the forms do too. */
export function hasNullCharacter(value: string): boolean {
  return value.includes('\u0000');
}

/** Orders names the Finnish way, so that for example Ä comes after Z. */
export function compareNames(first: string, second: string): number {
  return first.localeCompare(second, 'fi-FI');
}

/** A route parameter as a record id, or null when it is not a valid id. */
export function parseRecordId(value: string | undefined): number | null {
  if (!value) {
    return null;
  }
  for (const character of value) {
    if (character < '0' || character > '9') {
      return null;
    }
  }
  const id = Number(value);
  if (!Number.isSafeInteger(id) || id < 1) {
    return null;
  }
  return id;
}

/** browse: the list; view: one record; new: the add form; edit: the edit form of one record. */
export type DirectoryMode = 'browse' | 'view' | 'new' | 'edit' | 'missing';

export interface DirectoryLocation {
  mode: DirectoryMode;
  id: number | null;
}

/**
 * Reads the part of the address after the register, for example '' for the list, 'uusi' for
 * the add form, '3' for a record and '3/muokkaa' for its edit form. Anything else is missing.
 */
export function parseDirectoryPath(rest: string | undefined): DirectoryLocation {
  let path = '';
  if (rest) {
    path = rest;
  }
  while (path.endsWith('/')) {
    path = path.slice(0, -1);
  }
  if (path === '') {
    return { mode: 'browse', id: null };
  }
  if (path === 'uusi') {
    return { mode: 'new', id: null };
  }
  const parts = path.split('/');
  const id = parseRecordId(parts[0]);
  if (id === null || parts.length > 2) {
    return { mode: 'missing', id: null };
  }
  if (parts.length === 1) {
    return { mode: 'view', id };
  }
  if (parts[1] === 'muokkaa') {
    return { mode: 'edit', id };
  }
  return { mode: 'missing', id: null };
}

export const PREVIEW_SAVE_NOTICE = 'Kehitysesikatselu: tietoja ei tallennettu palvelimelle.';
export const LOAD_ERROR_MESSAGE = 'Tietoja ei voitu ladata. Yritä uudelleen.';
export const SAVE_ERROR_MESSAGE = 'Tallennus ei onnistunut. Yritä uudelleen.';
export const CLIENT_UNCONFIRMED_MESSAGE =
  'Tallennuksen onnistumista ei voitu varmistaa. Tarkista asiakaslista ennen uutta yritystä, ettei asiakas tallennu kahdesti.';
export const CHANGE_UNCONFIRMED_MESSAGE =
  'Muutoksen tallentumista ei voitu varmistaa. Tarkista tiedot ennen uutta yritystä.';
export const SERVICE_UNCONFIRMED_MESSAGE =
  'Tallennuksen onnistumista ei voitu varmistaa. Tarkista palvelulista ennen uutta yritystä, ettei palvelu tallennu kahdesti.';

/**
 * The message of a failed save. A save whose outcome is unknown may have been stored, so it is
 * never offered as a plain retry: the user checks the list first.
 */
export function saveErrorMessage(error: unknown, unconfirmedMessage: string): string {
  if (errorKindOf(error) === 'unknown-outcome') {
    return unconfirmedMessage;
  }
  return SAVE_ERROR_MESSAGE;
}
