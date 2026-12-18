import { useEffect, useRef } from 'react';
import { CircleCheck, Plus } from 'lucide-react';
import { Button } from '../../../components/Button';

interface SaveConfirmationProps {
  title: string;
  isPreview: boolean;
  /** Short facts about what was not saved, shown after the title. */
  notices?: string[];
  actionLabel?: string;
  onNew: () => void;
}

export function SaveConfirmation({
  title,
  isPreview,
  notices = [],
  actionLabel = 'Luo uusi käynti',
  onNew,
}: SaveConfirmationProps) {
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    headingRef.current?.focus();
  }, []);

  let previewNotice = null;
  if (isPreview) {
    previewNotice = <p>Kehitysesikatselu: tietoja ei tallennettu palvelimelle.</p>;
  }

  return (
    <div className="visit-confirmation" role="status">
      <CircleCheck aria-hidden="true" />
      <h2 ref={headingRef} tabIndex={-1}>
        {title}
      </h2>
      {previewNotice}
      {notices.map((notice) => (
        <p key={notice}>{notice}</p>
      ))}
      <Button icon={Plus} onClick={onNew}>
        {actionLabel}
      </Button>
    </div>
  );
}
