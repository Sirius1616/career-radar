import { Navigate, Outlet, Route, Routes, useNavigate } from "react-router-dom";
import { getToken, setToken } from "./api";
import LoginPage from "./pages/LoginPage";
import RegisterPage from "./pages/RegisterPage";
import DashboardLayout from "./pages/DashboardLayout";
import ProfilePage from "./pages/ProfilePage";
import PreferencesPage from "./pages/PreferencesPage";
import CvDocumentsPage from "./pages/CvDocumentsPage";
import JobsPage from "./pages/JobsPage";
import JobDetailPage from "./pages/JobDetailPage";
import JobsComparePage from "./pages/JobsComparePage";
import ActivityPage from "./pages/ActivityPage";

function RequireAuth() {
  return getToken() ? <Outlet /> : <Navigate to="/login" replace />;
}

export default function AppRoutes() {
  const navigate = useNavigate();
  const handleAuthed = () => navigate("/");
  return (
    <Routes>
      <Route
        path="/login"
        element={
          getToken() ? (
            <Navigate to="/" replace />
          ) : (
            <LoginPage onAuthed={handleAuthed} />
          )
        }
      />
      <Route
        path="/register"
        element={
          getToken() ? (
            <Navigate to="/" replace />
          ) : (
            <RegisterPage onAuthed={handleAuthed} />
          )
        }
      />
      <Route element={<RequireAuth />}>
        <Route element={<DashboardLayout />}>
          <Route index element={<Placeholder title="Overview" />} />
          <Route path="profile" element={<ProfilePage />} />
          <Route path="preferences" element={<PreferencesPage />} />
          <Route path="cv" element={<CvDocumentsPage />} />
          <Route path="jobs" element={<JobsPage />} />
          <Route path="jobs/compare" element={<JobsComparePage />} />
          <Route path="jobs/:jobId/detail" element={<JobDetailPage />} />
          <Route path="applications" element={<Placeholder title="Applications" />} />
          <Route path="activity" element={<ActivityPage />} />
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

function Placeholder({ title }: { title: string }) {
  return (
    <section>
      <h2>{title}</h2>
      <p>Coming in a later milestone.</p>
    </section>
  );
}

export { setToken };
