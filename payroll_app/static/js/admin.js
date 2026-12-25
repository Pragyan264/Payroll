(function () {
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

  function showToast(msg, isError = false) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    el.style.borderColor = isError ? "#E34234" : "#4B5A50";
    el.classList.add("show");
    setTimeout(() => el.classList.remove("show"), 3200);
  }

  async function api(url, options = {}) {
    const res = await fetch(url, {
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": getCsrfToken(),
      },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "Request failed");
    return data;
  }

  async function loadAdminData() {
    const data = await api("/api/admin/users");
    const users = data.users || [];
    const logs = data.audit_logs || [];

    const now = new Date();
    let twoFaCount = 0;
    let lockedCount = 0;
    let totalWorkers = 0;

    users.forEach((u) => {
      if (u.totp_enabled) twoFaCount += 1;
      if (u.locked_until && new Date(u.locked_until) > now) lockedCount += 1;
      totalWorkers += Number(u.active_workers || 0);
    });

    document.getElementById("adm-total-users").textContent = users.length;
    document.getElementById("adm-2fa-users").textContent = twoFaCount;
    document.getElementById("adm-locked-users").textContent = lockedCount;
    document.getElementById("adm-total-workers").textContent = totalWorkers;

    const tbody = document.getElementById("adm-users-tbody");
    if (!users.length) {
      tbody.innerHTML = `<tr><td colspan="9" class="muted">No users found.</td></tr>`;
    } else {
      tbody.innerHTML = users
        .map((u) => {
          const isLocked = u.locked_until && new Date(u.locked_until) > now;
          return `
          <tr>
            <td><strong>#${u.id}</strong></td>
            <td>
              <strong>${escapeHtml(u.full_name)}</strong>
              <div class="muted small">${escapeHtml(u.email)}</div>
            </td>
            <td>${escapeHtml(u.company_name)}</td>
            <td>
              <span class="badge ${u.is_admin ? "badge-indigo" : "badge-amber"}">
                ${u.is_admin ? "Admin" : "Owner"}
              </span>
            </td>
            <td>
              <span class="badge ${u.totp_enabled ? "badge-emerald" : "badge-amber"}">
                ${u.totp_enabled ? "Enabled" : "Off"}
              </span>
            </td>
            <td>${u.active_workers} / 9 workers &bull; ${u.payroll_runs_count} runs</td>
            <td>
              ${
                isLocked
                  ? `<span class="badge badge-rose">Locked (${u.failed_attempts} fails)</span>`
                  : `<span class="badge badge-emerald">Active (${u.failed_attempts} fails)</span>`
              }
            </td>
            <td class="muted small">${escapeHtml((u.created_at || "").slice(0, 10))}</td>
            <td>
              <div style="display:flex; gap:6px; flex-wrap:wrap;">
                ${
                  isLocked || u.failed_attempts > 0
                    ? `<button class="btn btn-primary btn-sm" onclick="window.__unlockUser(${u.id})">Unlock</button>`
                    : ""
                }
                <button class="btn btn-ghost btn-sm" onclick="window.__toggleAdmin(${u.id})">
                  ${u.is_admin ? "Revoke Admin" : "Make Admin"}
                </button>
              </div>
            </td>
          </tr>`;
        })
        .join("");
    }

    const auditEl = document.getElementById("adm-audit-list");
    if (!logs.length) {
      auditEl.innerHTML = `<div class="muted small">No audit logs recorded yet.</div>`;
    } else {
      auditEl.innerHTML = logs
        .map(
          (l) => `
        <div class="bonus-row">
          <div>
            <strong>${escapeHtml(l.event_type)}</strong>
            <div class="muted small">${escapeHtml(l.email || "System")} &bull; ${escapeHtml(l.detail)}</div>
          </div>
          <span class="muted small">${escapeHtml(l.ip_address || "")}</span>
        </div>`
        )
        .join("");
    }
  }

  window.__unlockUser = async (id) => {
    try {
      const res = await api(`/api/admin/users/${id}/unlock`, { method: "POST" });
      showToast(res.message);
      await loadAdminData();
    } catch (err) {
      showToast(err.message, true);
    }
  };

  window.__toggleAdmin = async (id) => {
    try {
      const res = await api(`/api/admin/users/${id}/toggle-admin`, { method: "POST" });
      showToast(res.message);
      await loadAdminData();
    } catch (err) {
      showToast(err.message, true);
    }
  };

  document.getElementById("adm-refresh-btn").addEventListener("click", () => {
    loadAdminData().catch((err) => showToast(err.message, true));
  });

  loadAdminData().catch((err) => showToast(err.message, true));
})();
