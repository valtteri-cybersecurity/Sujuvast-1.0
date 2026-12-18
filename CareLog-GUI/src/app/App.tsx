import { BrowserRouter } from 'react-router-dom';
import { AppRoutes } from './router';
import { SessionProvider } from './session/SessionContext';

export function App() {
  return (
    <BrowserRouter>
      <SessionProvider>
        <AppRoutes />
      </SessionProvider>
    </BrowserRouter>
  );
}
