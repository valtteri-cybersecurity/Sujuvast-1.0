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

// Only the static demo build loads the notice styles. The static mode check lets every other
// build drop the import, so the demo class names never reach the production stylesheet.
if (import.meta.env.MODE === 'demo') {
  import('./styles/demo.css');
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
