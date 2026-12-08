import { describe, expect, it } from 'vitest';

describe('test environment Web Storage', () => {
  it('provides working jsdom storage objects', () => {
    const storages = [window.localStorage, window.sessionStorage];

    for (const storage of storages) {
      expect(storage).toBeInstanceOf(window.Storage);
      storage.setItem('synthetic-key', 'synthetic-value');
      expect(storage.length).toBe(1);
      expect(storage.getItem('synthetic-key')).toBe('synthetic-value');
      storage.clear();
      expect(storage.length).toBe(0);
    }
  });
});
