import API from "./api";

export async function login(email, password) {
  const res = await API.post("/auth/login", {
    email,
    password,
  });
  return res.data;
}

export async function register(email, password) {
  const res = await API.post("/auth/register", {
    email,
    password,
  });
  return res.data;
}

export async function getMe() {
  const res = await API.get("/auth/me");
  return res.data;
}

export async function refreshSession() {
  const res = await API.post("/auth/refresh");
  return res.data;
}

export async function logoutUser() {
  const res = await API.post("/auth/logout");
  return res.data;
}
