import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './app/App';
import './styles/tokens.css';
import './styles/global.css';
import './styles/visits.css';
import './styles/mobile.css';
import './styles/visitModes.css';
import './styles/visitPlanning.css';
import './styles/directory.css';
import './styles/calendar.css';
import './styles/routes.css';
import './styles/reports.css';
import './styles/receipts.css';
import './styles/public.css';
import './styles/home.css';
import './styles/invitation.css';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
