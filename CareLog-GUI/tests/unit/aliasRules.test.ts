import { describe, expect, it } from 'vitest';
import {
  NICKNAME_CHARACTER_MESSAGE,
  NICKNAME_DIGITS_MESSAGE,
  NICKNAME_EMPTY_MESSAGE,
  NICKNAME_LENGTH_MESSAGE,
  NICKNAME_RESERVED_MESSAGE,
  checkNickname,
  filterAliasClients,
} from '../../src/features/clients/alias/aliasRules';

describe('checkNickname', () => {
  it('returns the stripped NFC form', () => {
    expect(checkNickname('  Pikku Pihlaja ')).toEqual({ nickname: 'Pikku Pihlaja', error: null });
    expect(checkNickname('René').nickname).toBe('René');
    expect(checkNickname('x'.repeat(60)).error).toBeNull();
    expect(checkNickname('Talo 1234').error).toBeNull();
    expect(checkNickname('Kotiapu').error).toBeNull();
  });

  it.each([
    ['', NICKNAME_EMPTY_MESSAGE],
    ['   ', NICKNAME_EMPTY_MESSAGE],
    ['́', NICKNAME_EMPTY_MESSAGE],
    ['a@b', NICKNAME_CHARACTER_MESSAGE],
    ['a＠b', NICKNAME_CHARACTER_MESSAGE],
    ['a​b', NICKNAME_CHARACTER_MESSAGE],
    ['a\nb', NICKNAME_CHARACTER_MESSAGE],
    ['ㅤ', NICKNAME_CHARACTER_MESSAGE],
    ['a\ud800', NICKNAME_CHARACTER_MESSAGE],
    ['x'.repeat(61), NICKNAME_LENGTH_MESSAGE],
    [' '.repeat(512) + 'a', NICKNAME_LENGTH_MESSAGE],
    ['12345', NICKNAME_DIGITS_MESSAGE],
    ['①②③④⑤', NICKNAME_DIGITS_MESSAGE],
    ['Koti', NICKNAME_RESERVED_MESSAGE],
    [' KOTİ ', NICKNAME_RESERVED_MESSAGE],
    ['Ｋｏｔｉ', NICKNAME_RESERVED_MESSAGE],
    ['Kotí', NICKNAME_RESERVED_MESSAGE],
  ])('refuses %j', (value, message) => {
    expect(checkNickname(value)).toEqual({ nickname: null, error: message });
  });
});

describe('filterAliasClients', () => {
  it('returns the active matches by nickname', () => {
    const clients = [
      { id: 1, nickname: 'Omena', archived: false },
      { id: 2, nickname: 'Mansikka', archived: false },
      { id: 3, nickname: 'Vanha omena', archived: true },
    ];

    expect(filterAliasClients(clients, '').map((client) => client.id)).toEqual([2, 1]);
    expect(filterAliasClients(clients, 'OMENA').map((client) => client.id)).toEqual([1]);
  });
});
