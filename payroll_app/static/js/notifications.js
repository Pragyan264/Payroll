(function () {
  const toggleBtn = document.getElementById("notif-toggle-btn");
  const dropdown = document.getElementById("notif-dropdown");
  const badge = document.getElementById("notif-badge");
  const listEl = document.getElementById("notif-list");
  const readAllBtn = document.getElementById("notif-read-all-btn");
  if (!toggleBtn || !dropdown) return;

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function getCsrfToken() {
    return document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
  }

  async function fetchNotifications() {
    try {
      const res = await fetch("/api/notifications");
      if (!res.ok) return;
      const data = await res.json();
      const items = data.notifications || [];
      const unread = Number(data.unread_count || 0);

      if (unread > 0) {
        badge.textContent = unread > 99 ? "99+" : String(unread);
        badge.classList.add("show");
      } else {
        badge.classList.remove("show");
      }

      if (!items.length) {
        listEl.innerHTML = `<div class="muted small">No notifications yet.</div>`;
      } else {
        listEl.innerHTML = items
          .map(
            (n) => `
          <a href="${escapeHtml(n.link)}" class="notif-item ${n.is_read ? "" : "unread"}" data-notif-id="${n.id}">
            <div style="display:flex; justify-content:space-between; gap:6px; align-items:center;">
              <strong>${escapeHtml(n.title)}</strong>
              ${n.is_read ? "" : `<span class="badge badge-rose">New</span>`}
            </div>
            <div class="muted small" style="margin-top:3px;">${escapeHtml(n.message)}</div>
          </a>`
          )
          .join("");

        listEl.querySelectorAll("[data-notif-id]").forEach((el) => {
          el.addEventListener("click", () => {
            const id = el.getAttribute("data-notif-id");
            fetch(`/api/notifications/${id}/read`, {
              method: "POST",
              headers: { "X-CSRFToken": getCsrfToken() },
            }).catch(() => {});
          });
        });
      }
    } catch {
      // ignore transient network errors
    }
  }

  toggleBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const isOpening = !dropdown.classList.contains("open");
    if (isOpening) {
      const rect = toggleBtn.getBoundingClientRect();
      if (rect.right < 350) {
        dropdown.style.left = "0";
        dropdown.style.right = "auto";
      } else {
        dropdown.style.right = "0";
        dropdown.style.left = "auto";
      }
    }
    dropdown.classList.toggle("open");
  });

  document.addEventListener("click", (e) => {
    if (!document.getElementById("notif-wrap")?.contains(e.target)) {
      dropdown.classList.remove("open");
    }
  });

  readAllBtn?.addEventListener("click", async () => {
    await fetch("/api/notifications/read-all", {
      method: "POST",
      headers: { "X-CSRFToken": getCsrfToken() },
    }).catch(() => {});
    await fetchNotifications();
  });

  fetchNotifications();
  setInterval(fetchNotifications, 15000);
})();
