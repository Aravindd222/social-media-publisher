import API from "./api";


/**
 * Publish or schedule a post
 * @param {Object} payload
 * @param {string} payload.platform - "linkedin"
 * @param {string} payload.content
 * @param {string|null} payload.scheduled_at
 */
export async function createPost(payload) {
  try {
    const url = payload.platform === "linkedin" && payload.scheduled_at ? "/social/schedule/linkedin" : "/social/publish";
    const res = await API.post(url, payload);
    return res.data;
  } catch (err) {
    console.error("Create post failed:", err);

    const message =
      err.response?.data?.detail ||
      err.response?.data?.message ||
      "Failed to publish post";

    throw new Error(message);
  }
}


export const getMyPosts = async () => {
  const res = await API.get("/posts/me");
  return res.data;
};

// Only scheduled
export const getScheduledPosts = async () => {
  return (await API.get("/posts/me", {
    params: { status: "scheduled" }
  })).data;
};

// History (paginated + optional status filter)
export const getHistoryPosts = async ({ limit = 20, offset = 0, status = "" } = {}) => {
  const params = { limit, offset };
  if (status) {
    params.status = status;
  }
  const res = await API.get("/posts/me", { params });
  const totalHeader = res.headers["x-total-count"];
  return {
    items: res.data,
    total: totalHeader !== undefined ? Number(totalHeader) : res.data.length,
  };
};

export const retryPost = async (postId, confirmNotPublished = false) => {
  const res = await API.post(`/posts/${postId}/retry`, {
    confirm_not_published: confirmNotPublished,
  });
  return res.data;
};

export const resolvePost = async (postId, payload) => {
  const res = await API.post(`/posts/${postId}/resolve`, payload);
  return res.data;
};

export async function getSocialStatus() {
  const res = await API.get("/social/status");
  return res.data;
}

export const getDashboardSummary = async () => {
  const res = await API.get("/posts/summary");
  return res.data;
};


// get single post
export const getPostById = async (postId) => {
  const res = await API.get(`/posts/${postId}`);
  return res.data;
};

// edit scheduled post (IMPORTANT: social endpoint)
export const editScheduledPost = async (postId, formData) => {
  const res = await API.put(`/social/${postId}`, formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
  });
  return res.data;
};

// cancel scheduled post
export const cancelScheduledPost = async (postId) => {
  const res = await API.delete(`/posts/${postId}`);
  return res.data;
};