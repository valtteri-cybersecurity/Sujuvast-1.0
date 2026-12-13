// The input rules of the alias nickname (Kutsumanimi). The backend
// (carelog/profiles/alias/alias_rules.py) is the authority; these checks only tell the user
// early what it would refuse.
import { characterCount, compareNames, matchesSearch } from '../../directory/directoryRules';
import type { AliasClientRecord } from '../../../types/aliasClient';

export const NICKNAME_MAX_LENGTH = 60;
const NICKNAME_MAX_INPUT_LENGTH = 512;
const NICKNAME_MAX_DIGITS = 4;
const RESERVED_WORD = 'koti';

export const NICKNAME_EMPTY_MESSAGE = 'Anna kutsumanimi.';
export const NICKNAME_LENGTH_MESSAGE = `Kutsumanimi voi olla enintään ${NICKNAME_MAX_LENGTH} merkkiä.`;
export const NICKNAME_CHARACTER_MESSAGE = 'Kutsumanimessä on merkki, jota ei voi tallentaa.';
export const NICKNAME_DIGITS_MESSAGE = `Kutsumanimessä voi olla enintään ${NICKNAME_MAX_DIGITS} numeroa.`;
export const NICKNAME_RESERVED_MESSAGE = 'Koti on varattu sana. Valitse toinen kutsumanimi.';

const FORBIDDEN_CATEGORY = /[\p{Cc}\p{Cf}\p{Cn}\p{Co}\p{Cs}\p{Zl}\p{Zp}]/u;
/** Characters that are letters, symbols or marks but look empty. */
const BLANK_CHARACTERS = new Set([
  '͏',
  'ᅟ',
  'ᅠ',
  '឴',
  '឵',
  '᠎',
  '⠀',
  'ㅤ',
  'ﾠ',
  '￼',
]);
const VISIBLE_CATEGORY = /[\p{L}\p{N}\p{P}\p{S}]/u;
const DIGIT = /\p{Nd}/u;
const MARK = /\p{M}/u;

/** The text that the reserved word and the at sign are compared with; never stored. */
function comparisonKey(value: string): string {
  let kept = '';
  for (const character of value.normalize('NFKC').toLowerCase().normalize('NFKD')) {
    if (!MARK.test(character)) {
      kept += character;
    }
  }
  return kept.trim();
}

function countDigits(value: string): number {
  let count = 0;
  for (const character of value) {
    if (DIGIT.test(character)) {
      count += 1;
    }
  }
  return count;
}

export interface NicknameCheck {
  /** The accepted form that is sent, or null when refused. */
  nickname: string | null;
  error: string | null;
}

function refused(error: string): NicknameCheck {
  return { nickname: null, error };
}

export function checkNickname(value: string): NicknameCheck {
  if (value.length > NICKNAME_MAX_INPUT_LENGTH) {
    return refused(NICKNAME_LENGTH_MESSAGE);
  }
  for (const character of value) {
    if (FORBIDDEN_CATEGORY.test(character) || BLANK_CHARACTERS.has(character) || character === '@') {
      return refused(NICKNAME_CHARACTER_MESSAGE);
    }
  }
  const key = comparisonKey(value);
  if (key.includes('@')) {
    return refused(NICKNAME_CHARACTER_MESSAGE);
  }
  const nickname = value.normalize('NFC').trim();
  if (!VISIBLE_CATEGORY.test(nickname)) {
    return refused(NICKNAME_EMPTY_MESSAGE);
  }
  if (characterCount(nickname) > NICKNAME_MAX_LENGTH) {
    return refused(NICKNAME_LENGTH_MESSAGE);
  }
  const digits = Math.max(countDigits(nickname), countDigits(nickname.normalize('NFKC')));
  if (digits > NICKNAME_MAX_DIGITS) {
    return refused(NICKNAME_DIGITS_MESSAGE);
  }
  if (key === RESERVED_WORD) {
    return refused(NICKNAME_RESERVED_MESSAGE);
  }
  return { nickname, error: null };
}

function compareAliasClients(first: AliasClientRecord, second: AliasClientRecord): number {
  return compareNames(first.nickname, second.nickname);
}

/** The active clients whose nickname contains the search, by nickname. */
export function filterAliasClients(clients: AliasClientRecord[], query: string): AliasClientRecord[] {
  const found: AliasClientRecord[] = [];
  for (const client of clients) {
    if (!client.archived && matchesSearch([client.nickname], query)) {
      found.push(client);
    }
  }
  found.sort(compareAliasClients);
  return found;
}
