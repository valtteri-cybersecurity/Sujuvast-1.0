import type { ReactNode } from 'react';
import { Card } from '../../components/Card';
import { useCompactLayout } from '../../hooks/useCompactLayout';

interface DirectoryLayoutProps {
  list: ReactNode;
  detail: ReactNode;
  /** True while the list is the page, false while a record or a form is open. */
  isBrowsing: boolean;
}

/**
 * A register: the list beside the open record on a wide screen. A compact screen shows one of
 * them at a time, the list first.
 */
export function DirectoryLayout({ list, detail, isBrowsing }: DirectoryLayoutProps) {
  const isCompact = useCompactLayout();
  let listArea: ReactNode = list;
  let detailArea: ReactNode = (
    <Card as="div" className="directory__detail">
      {detail}
    </Card>
  );
  if (isCompact) {
    if (isBrowsing) {
      detailArea = null;
    } else {
      listArea = null;
    }
  }
  return (
    <div className="directory">
      {listArea}
      {detailArea}
    </div>
  );
}
