import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { AppShell } from './components/AppShell';
import { HomePage } from './pages/HomePage';
import { SessionsPage } from './pages/SessionsPage';
import { ResearchDetailPage } from './pages/ResearchDetailPage';

export default function App() {
  return (
    <BrowserRouter>
      <AppShell>
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/sessions" element={<SessionsPage />} />
          <Route path="/sessions/:id" element={<ResearchDetailPage />} />
        </Routes>
      </AppShell>
    </BrowserRouter>
  );
}
