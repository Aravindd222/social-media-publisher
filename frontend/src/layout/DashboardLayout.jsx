import { Outlet, useLocation } from "react-router-dom";
import Sidebar from "../components/Sidebar";
import Topbar from "../components/Topbar";

export default function DashboardLayout({ loggedIn, onLogout }) {
  const location = useLocation();

  return (
    <div className="flex min-h-screen bg-[#f5f7fb]">
      <Sidebar />

      <div className="flex-1 flex flex-col">
        <Topbar loggedIn={loggedIn} onLogout={onLogout} />

        <main
          key={location.pathname}
          className="flex-1 p-8 animate-pageEnter"
        >
          <Outlet />
        </main>
      </div>
    </div>
  );
}
