/**
 * Moves focus to a field after an error. A field inside a closed panel is reached
 * through its toggle, and a group of choices through its first choice.
 */
export function focusField(id: string) {
  let field = document.getElementById(id);
  if (field?.closest('[hidden]')) {
    field = document.getElementById(`${id}-toggle`);
  }
  if (field && field.getAttribute('role') === 'group') {
    field = field.querySelector('button');
  }
  field?.focus();
}

/** Focuses the first field that has an error, in the order the ids are given. */
export function focusFirstInvalid(ids: string[], errors: Record<string, string | undefined>) {
  for (const id of ids) {
    if (errors[id]) {
      // Wait for the field to be shown, for example a panel that an error opens.
      window.setTimeout(() => focusField(id), 0);
      return;
    }
  }
}

/** Brings a part that was just opened into view, as far as it is needed. */
export function revealPanel(id: string) {
  window.requestAnimationFrame(() => {
    document.getElementById(id)?.scrollIntoView?.({ block: 'nearest' });
  });
}
