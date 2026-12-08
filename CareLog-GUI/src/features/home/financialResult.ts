function isFiniteCents(value: number | null | undefined): value is number {
  return value !== null && value !== undefined && Number.isFinite(value);
}

export function calculateFinancialResultCents(
  serviceValueCents: number | null | undefined,
  expenseTotalCents: number | null | undefined,
): number | null {
  if (!isFiniteCents(serviceValueCents) || !isFiniteCents(expenseTotalCents)) {
    return null;
  }

  return serviceValueCents - expenseTotalCents;
}

export function formatFinnishCurrency(cents: number | null | undefined): string {
  if (!isFiniteCents(cents)) {
    return 'Ei saatavilla';
  }

  const roundedCents = Math.round(cents);
  const absoluteCents = Math.abs(roundedCents);
  const euros = Math.floor(absoluteCents / 100);
  const remainingCents = String(absoluteCents % 100).padStart(2, '0');
  let sign = '';
  if (roundedCents < 0) {
    sign = '-';
  }

  return `${sign}${euros},${remainingCents} €`;
}
