import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";

import { AuthProvider, useAuth } from "./context/AuthContext";
import DashboardLayout from "./layout/DashboardLayout";
import ErrorBoundary from "./components/ErrorBoundary";

import Dashboard from "./pages/Dashboard";
import CreatePost from "./pages/CreatePost";
import Scheduled from "./pages/Scheduled";
import History from "./pages/History";
import Settings from "./pages/Settings";
import Login from "./pages/Login";
import EditScheduled from "./pages/EditScheduled";

function AppRoutes() {
  const { user, loading, login, logout } = useAuth();

  if (loading) {
    return <div className="flex h-screen items-center justify-center">Loading...</div>;
  }

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<Login onLogin={login} />} />

        {user ? (
          <Route element={<DashboardLayout loggedIn={Boolean(user)} onLogout={logout} />}>
            <Route path="/" element={<Dashboard />} />
            <Route path="/create" element={<CreatePost />} />
            <Route path="/scheduled" element={<Scheduled />} />
            <Route path="/scheduled/:id/edit" element={<EditScheduled />} />
            <Route path="/history" element={<History />} />
            <Route path="/settings" element={<Settings />} />
          </Route>
        ) : (
          <Route path="*" element={<Navigate to="/login" replace />} />
        )}
      </Routes>
    </BrowserRouter>
  );
}

export default function App() {
  return (
    <ErrorBoundary>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </ErrorBoundary>
  );
}
