import { Archive, ArchiveRestore, ChevronDown, ChevronUp } from 'lucide-react';
import { Button } from '../../components/Button';

interface MoreButtonProps {
  controls: string;
  isExpanded: boolean;
  /** The name of the record, when several rows each have their own button. */
  recordName?: string;
  onToggle: () => void;
}

/** Opens the rarely needed actions of a record below its title row. */
export function MoreButton({ controls, isExpanded, recordName = '', onToggle }: MoreButtonProps) {
  let Icon = ChevronDown;
  if (isExpanded) {
    Icon = ChevronUp;
  }
  // The name begins with the visible text, so that speech control finds the button.
  let accessibleName: string | undefined;
  if (recordName) {
    accessibleName = `Lisävalinnat: ${recordName}`;
  }
  return (
    <Button
      variant="secondary"
      trailingIcon={Icon}
      className="directory-detail__more"
      aria-expanded={isExpanded}
      aria-controls={controls}
      aria-label={accessibleName}
      onClick={onToggle}
    >
      Lisävalinnat
    </Button>
  );
}

interface ArchivePanelProps {
  id: string;
  archived: boolean;
  /** For example Arkistoi asiakas. */
  archiveLabel: string;
  isBusy: boolean;
  onArchive: () => void;
  onRestore: () => void;
}

/**
 * Archiving keeps the record but takes it out of new visits. It can always be undone here,
 * so it asks for no confirmation.
 */
export function ArchivePanel({ id, archived, archiveLabel, isBusy, onArchive, onRestore }: ArchivePanelProps) {
  let action = (
    <Button variant="secondary" icon={Archive} disabled={isBusy} onClick={onArchive}>
      {archiveLabel}
    </Button>
  );
  if (archived) {
    action = (
      <Button variant="secondary" icon={ArchiveRestore} disabled={isBusy} onClick={onRestore}>
        Palauta aktiiviseksi
      </Button>
    );
  }
  return (
    <div className="directory-detail__panel" id={id}>
      {action}
    </div>
  );
}
