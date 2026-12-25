import { useCallback, useEffect, useState } from "react";
import Table from "../components/Table";
import { getHistoryPosts, resolvePost, retryPost } from "../api/posts";

const PAGE_SIZE = 20;

export default function History() {
  const [posts, setPosts] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [statusFilter, setStatusFilter] = useState("");

  const loadPosts = useCallback(async () => {
    const res = await getHistoryPosts({
      limit: PAGE_SIZE,
      offset,
      status: statusFilter,
    });
    setPosts(res.items || []);
    setTotal(res.total ?? 0);
  }, [offset, statusFilter]);

  useEffect(() => {
    let active = true;
    getHistoryPosts({ limit: PAGE_SIZE, offset, status: statusFilter })
      .then((res) => {
        if (!active) return;
        setPosts(res.items || []);
        setTotal(res.total ?? 0);
      })
      .catch(console.error);
    return () => {
      active = false;
    };
  }, [offset, statusFilter]);

  const handleRetry = async (post) => {
    const errLower = (post.error_message || "").toLowerCase();
    const isAmbiguous =
      errLower.includes("outcome unknown") || errLower.includes("read timeout");

    let confirmNotPublished = false;
    if (isAmbiguous) {
      const ok = window.confirm(
        "The previous publish attempt timed out and may have succeeded on the platform. Confirm it was NOT published before retrying?"
      );
      if (!ok) return;
      confirmNotPublished = true;
    }

    try {
      await retryPost(post.id, confirmNotPublished);
      await loadPosts();
    } catch (err) {
      alert(err.response?.data?.detail || "Retry failed");
    }
  };

  const handleResolve = async (post) => {
    const markPublished = window.confirm(
      "Click OK to mark this post as Published, or Cancel to mark it as Failed."
    );
    const action = markPublished ? "mark_published" : "mark_failed";
    try {
      await resolvePost(post.id, { action });
      await loadPosts();
    } catch (err) {
      alert(err.response?.data?.detail || "Resolve failed");
    }
  };

  const columns = ["Content", "Platform", "Status", "Date", "Actions"];

  const badge = (post) => {
    const map = {
      scheduled: "bg-yellow-100 text-yellow-700",
      queued: "bg-blue-100 text-blue-700",
      publishing: "bg-indigo-100 text-indigo-700",
      retrying: "bg-orange-100 text-orange-700",
      published: "bg-green-100 text-green-700",
      failed: "bg-red-100 text-red-600",
      cancelled: "bg-gray-100 text-gray-600",
    };

    return (
      <div>
        <span
          className={`${map[post.status] || "bg-gray-100 text-gray-700"} px-3 py-1 rounded-full text-xs capitalize`}
        >
          {post.status}
        </span>
        {post.error_message && (
          <p
            className="mt-1 max-w-xs truncate text-xs text-red-600"
            title={post.error_message}
          >
            {post.error_message}
          </p>
        )}
      </div>
    );
  };

  const data = posts.map((p) => ({
    content: p.content,
    platform: p.platform,
    status: badge(p),
    date: new Date(p.published_at || p.created_at).toLocaleDateString(),
    actions: (
      <div className="flex gap-2">
        {p.status === "failed" && (
          <button
            type="button"
            onClick={() => handleRetry(p)}
            className="rounded px-2.5 py-1 text-xs font-medium text-indigo-600 hover:bg-indigo-50"
          >
            Retry
          </button>
        )}
        {(p.status === "publishing" || p.status === "failed") && (
          <button
            type="button"
            onClick={() => handleResolve(p)}
            className="rounded px-2.5 py-1 text-xs font-medium text-gray-600 hover:bg-gray-100"
          >
            Resolve
          </button>
        )}
      </div>
    ),
  }));

  return (
    <div>
      <div className="flex items-center justify-between rounded-t-xl gradient-info px-6 py-4 bg-indigo-600">
        <div>
          <h1 className="text-lg font-semibold text-white">Publishing History</h1>
          <p className="text-sm text-white/70">
            Record of all published and attempted posts
          </p>
        </div>
        <select
          value={statusFilter}
          onChange={(e) => {
            setOffset(0);
            setStatusFilter(e.target.value);
          }}
          className="rounded-lg bg-white px-3 py-1.5 text-sm text-gray-700"
        >
          <option value="">All statuses</option>
          <option value="published">Published</option>
          <option value="failed">Failed</option>
          <option value="publishing">Publishing</option>
          <option value="retrying">Retrying</option>
          <option value="queued">Queued</option>
          <option value="scheduled">Scheduled</option>
          <option value="cancelled">Cancelled</option>
        </select>
      </div>

      <Table columns={columns} data={data} />

      <div className="mt-4 flex items-center justify-between px-2 text-sm text-gray-600">
        <span>
          Showing {posts.length === 0 ? 0 : offset + 1}–{offset + posts.length} of {total}
        </span>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={offset === 0}
            onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
            className="rounded border px-3 py-1 disabled:opacity-40"
          >
            Previous
          </button>
          <button
            type="button"
            disabled={offset + PAGE_SIZE >= total}
            onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
            className="rounded border px-3 py-1 disabled:opacity-40"
          >
            Next
          </button>
        </div>
      </div>
    </div>
  );
}
