import type { InvitationAcknowledgements } from '../api/invitationApi';

let invitationToken = '';
let pendingDocuments: InvitationAcknowledgements | null = null;
let clearTimer: ReturnType<typeof setTimeout> | null = null;

function cancelClearTimer() {
  if (clearTimer !== null) {
    clearTimeout(clearTimer);
    clearTimer = null;
  }
}

function copyWithoutInvitationToken(value: unknown): unknown {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    return value;
  }

  const source = value as Record<string, unknown>;
  const copy: Record<string, unknown> = {};
  for (const key of Object.keys(source)) {
    if (key !== 'invitationToken') {
      copy[key] = source[key];
    }
  }

  const userState = source.usr;
  if (typeof userState === 'object' && userState !== null && !Array.isArray(userState)) {
    const userCopy: Record<string, unknown> = {};
    const userRecord = userState as Record<string, unknown>;
    for (const key of Object.keys(userRecord)) {
      if (key !== 'invitationToken') {
        userCopy[key] = userRecord[key];
      }
    }
    copy.usr = userCopy;
  }
  return copy;
}

function removeInvitationFragment() {
  const safePath = `${window.location.pathname}${window.location.search}`;
  const safeState = copyWithoutInvitationToken(window.history.state);
  window.history.replaceState(safeState, document.title, safePath);
}

export function captureInvitationTokenFromLocation(): string {
  cancelClearTimer();
  const hash = window.location.hash;
  if (hash.startsWith('#t=')) {
    pendingDocuments = null;
    invitationToken = hash.slice(3);
  }
  removeInvitationFragment();
  return invitationToken;
}

export function getInvitationToken(): string {
  return invitationToken;
}

export function rememberInvitationDocuments(token: string, documents: InvitationAcknowledgements) {
  if (!token || token !== invitationToken) return false;
  pendingDocuments = { ...documents };
  return true;
}

export function getInvitationDocuments(token: string): InvitationAcknowledgements | null {
  if (!token || token !== invitationToken || !pendingDocuments) return null;
  return { ...pendingDocuments };
}

export function clearInvitationToken() {
  cancelClearTimer();
  invitationToken = '';
  pendingDocuments = null;
}

export function cancelScheduledInvitationClear() {
  cancelClearTimer();
}

export function scheduleInvitationClear() {
  cancelClearTimer();
  clearTimer = setTimeout(() => {
    invitationToken = '';
    pendingDocuments = null;
    clearTimer = null;
  }, 0);
}
