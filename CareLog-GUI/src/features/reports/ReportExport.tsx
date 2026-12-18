import { useRef, useState } from 'react';
import { FileSpreadsheet } from 'lucide-react';
import { Button } from '../../components/Button';
import { StatusBanner } from '../../components/StatusBanner';
import { errorKindOf } from '../visits/visitGateway';
import type { ReportGateway, ReportQuery } from './reportGateway';

/** How long the made file stays readable for the browser to save it. */
export const FILE_KEPT_MS = 40000;

interface ExportMessage {
  text: string;
  variant: 'info' | 'error';
}

interface ReportExportProps {
  exportReport: ReportGateway['exportReport'];
  /** The report on the screen, or null while none is shown. */
  query: ReportQuery | null;
}

/**
 * Vie Exceliin. The file is made by the backend (REP-V1); the page only saves what it gets.
 * While no export is available, the button says so and nothing claims that a file was made.
 */
export function ReportExport({ exportReport, query }: ReportExportProps) {
  const [message, setMessage] = useState<ExportMessage | null>(null);
  const [isExporting, setIsExporting] = useState(false);
  const exporting = useRef(false);
  const isAvailable = exportReport !== null && query !== null;

  async function startExport() {
    if (exportReport === null) {
      setMessage({ text: 'Excel-vienti ei ole vielä käytettävissä. Tiedostoa ei muodostettu.', variant: 'info' });
      return;
    }
    if (query === null) {
      setMessage({ text: 'Valitse ensin raportti, jonka voi viedä.', variant: 'info' });
      return;
    }
    if (exporting.current) {
      return;
    }
    exporting.current = true;
    setIsExporting(true);
    setMessage(null);
    try {
      const file = await exportReport(query);
      const url = URL.createObjectURL(file.content);
      const link = document.createElement('a');
      link.href = url;
      link.download = file.fileName;
      // Some browsers start a download only from a link in the page and read the file later.
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), FILE_KEPT_MS);
      setMessage({ text: `Excel-tiedosto ${file.fileName} muodostettiin.`, variant: 'info' });
    } catch (error) {
      // A limited report is refused: the backend exports only the whole organization.
      const isLimited = query.clientId !== null || query.serviceId !== null;
      if (errorKindOf(error) === 'invalid' && isLimited) {
        setMessage({
          text: 'Excel-vienti koskee koko organisaatiota. Poista asiakas- ja palvelurajaus ennen vientiä.',
          variant: 'error',
        });
      } else {
        setMessage({ text: 'Excel-tiedoston muodostaminen epäonnistui. Yritä uudelleen.', variant: 'error' });
      }
    } finally {
      exporting.current = false;
      setIsExporting(false);
    }
  }

  let note = null;
  if (exportReport === null) {
    note = (
      <span id="reports-export-note" className="reports-export__note">
        Ei vielä käytettävissä
      </span>
    );
  }
  let banner = null;
  if (message) {
    banner = <StatusBanner variant={message.variant} message={message.text} onDismiss={() => setMessage(null)} />;
  }
  let describedBy: string | undefined;
  if (note) {
    describedBy = 'reports-export-note';
  }

  return (
    <div className="reports-export">
      <div className="reports-export__row">
        <Button
          variant="secondary"
          icon={FileSpreadsheet}
          aria-disabled={!isAvailable || isExporting}
          aria-describedby={describedBy}
          onClick={startExport}
        >
          Vie Exceliin
        </Button>
        {note}
      </div>
      {banner}
    </div>
  );
}
