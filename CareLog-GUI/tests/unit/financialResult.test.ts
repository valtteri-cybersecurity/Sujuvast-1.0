import { describe, expect, it } from 'vitest';
import { calculateFinancialResultCents, formatFinnishCurrency } from '../../src/features/home/financialResult';

describe('financial result', () => {
  it('subtracts expenses from service value', () => {
    expect(calculateFinancialResultCents(18000, 3150)).toBe(14850);
    expect(calculateFinancialResultCents(78000, 13500)).toBe(64500);
  });

  it('returns a negative result when expenses exceed service value', () => {
    expect(calculateFinancialResultCents(10000, 12550)).toBe(-2550);
  });

  it('returns zero when service value and expenses are equal', () => {
    expect(calculateFinancialResultCents(5000, 5000)).toBe(0);
  });

  it('returns null for unavailable or invalid financial inputs', () => {
    expect(calculateFinancialResultCents(null, 100)).toBeNull();
    expect(calculateFinancialResultCents(100, null)).toBeNull();
    expect(calculateFinancialResultCents(undefined, 100)).toBeNull();
    expect(calculateFinancialResultCents(100, undefined)).toBeNull();
    expect(calculateFinancialResultCents(Number.NaN, 100)).toBeNull();
    expect(calculateFinancialResultCents(100, Number.NaN)).toBeNull();
  });
});

describe('Finnish currency formatting', () => {
  it('formats positive, negative and zero cent values', () => {
    expect(formatFinnishCurrency(14850)).toBe('148,50 €');
    expect(formatFinnishCurrency(64500)).toBe('645,00 €');
    expect(formatFinnishCurrency(-2550)).toBe('-25,50 €');
    expect(formatFinnishCurrency(0)).toBe('0,00 €');
  });

  it('reports unavailable and invalid values without formatting them', () => {
    expect(formatFinnishCurrency(null)).toBe('Ei saatavilla');
    expect(formatFinnishCurrency(undefined)).toBe('Ei saatavilla');
    expect(formatFinnishCurrency(Number.NaN)).toBe('Ei saatavilla');
  });
});
