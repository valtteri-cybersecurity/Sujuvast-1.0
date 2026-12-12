/** The small notice of the static demo build. Other builds render nothing and drop the text. */
export function DemoNotice() {
  if (import.meta.env.MODE !== 'demo') {
    return null;
  }

  return (
    <p className="demo-notice" data-testid="demo-notice">
      Esittelyversio – vain esimerkkitietoja
    </p>
  );
}
