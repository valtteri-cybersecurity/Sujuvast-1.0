import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';
import { clearInvitationToken } from '../../src/app/invitationSecret';

afterEach(() => {
  cleanup();
  clearInvitationToken();
  window.localStorage.clear();
  window.sessionStorage.clear();
});
