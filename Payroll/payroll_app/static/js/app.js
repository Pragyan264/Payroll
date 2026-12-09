(function () {
  const state = {
    month: document.getElementById("month-picker")?.value || "",
    employees: [],
    summary: {},
    maxTeamSize: 9,
    attTarget: null,
  };

  const fmt = (val) =>
    "$" + Number(val || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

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
    el.style.borderColor = isError ? "#f43f5e" : "#10b981";
    el.classList.add("show");
    setTimeout(() => el.classList.remove("show"), 3200);
  }

  // 3D Tilt effect for [data-tilt] cards
  function initTiltCards() {
    document.querySelectorAll("[data-tilt]").forEach((card) => {
      if (card.dataset.tiltBound) return;
      card.dataset.tiltBound = "1";
      card.addEventListener("mousemove", (e) => {
        const rect = card.getBoundingClientRect();
        const x = e.clientX - rect.left;
        const y = e.clientY - rect.top;
        const rx = ((y / rect.height) - 0.5) * -10;
        const ry = ((x / rect.width) - 0.5) * 10;
        card.style.transform = `perspective(900px) rotateX(${rx}deg) rotateY(${ry}deg) translateZ(4px)`;
        card.style.setProperty("--mx", `${(x / rect.width) * 100}%`);
        card.style.setProperty("--my", `${(y / rect.height) * 100}%`);
      });
      card.addEventListener("mouseleave", () => {
        card.style.transform = "perspective(900px) rotateX(0deg) rotateY(0deg) translateZ(0px)";
      });
    });
  }

  function openModal(id) {
    document.getElementById(id)?.classList.add("open");
  }

  function closeModal(id) {
    document.getElementById(id)?.classList.remove("open");
  }

  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.close));
  });

  async function api(url, options = {}) {
    const res = await fetch(url, {
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": getCsrfToken(),
      },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || "Request failed");
    }
    return data;
  }

  async function loadOverview() {
    state.month = document.getElementById("month-picker").value;
    document.getElementById("export-csv-btn").href = `/api/payroll/export-csv?month=${encodeURIComponent(state.month)}`;

    const data = await api(`/api/overview?month=${encodeURIComponent(state.month)}`);
    state.employees = data.employees || [];
    state.summary = data.summary || {};
    state.maxTeamSize = data.max_team_size || 9;

    // KPIs
    document.getElementById("team-cap-badge").textContent = `${state.summary.employee_count || 0} / ${state.maxTeamSize} workers`;
    document.getElementById("kpi-net").textContent = fmt(state.summary.total_net);
    document.getElementById("kpi-gross-sub").textContent = `Gross: ${fmt(state.summary.total_gross)} | Base: ${fmt(state.summary.total_base)}`;
    document.getElementById("kpi-ot").textContent = fmt(state.summary.total_overtime);
    document.getElementById("kpi-ot-hours").textContent = `${Number(state.summary.total_overtime_hours || 0).toFixed(1)} hrs logged`;
    document.getElementById("kpi-bonus").textContent = fmt(state.summary.total_bonus);
    document.getElementById("kpi-deductions").textContent = fmt(state.summary.total_deductions);
    document.getElementById("kpi-workers-sub").textContent = `${state.summary.employee_count || 0} active workers`;
    document.getElementById("kpi-run-status").textContent = data.payroll_run
      ? `Finalized (${data.payroll_run.status})`
      : "Draft — click One-Click Payroll";

    renderTable(state.employees);
    renderCharts(data.charts || {});
    renderInsights(data.insights || []);
    renderBonuses(data.bonuses || []);
    renderHistory(data.history || []);
  }

  function renderTable(rows) {
    const tbody = document.getElementById("payroll-tbody");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="9" class="muted">No active workers yet. Click "+ Add Worker" to get started.</td></tr>`;
      return;
    }

    tbody.innerHTML = rows
      .map(
        (r) => `
      <tr>
        <td>
          <strong>${escapeHtml(r.full_name)}</strong>
          <div class="muted small">${escapeHtml(r.emp_code)} &bull; ${escapeHtml(r.role)}</div>
        </td>
        <td>${fmt(r.monthly_salary)}</td>
        <td>
          <span class="badge badge-indigo">${r.present_days}P</span>
          <span class="badge badge-emerald">${r.paid_leave_days}PL</span>
          ${r.effective_unpaid_days > 0 ? `<span class="badge badge-rose">${r.effective_unpaid_days}UL</span>` : ""}
        </td>
        <td>
          <span class="badge ${r.paid_leave_remaining <= 2 ? "badge-amber" : "badge-emerald"}">
            ${r.paid_leave_remaining} / ${r.paid_leave_quota}d
          </span>
        </td>
        <td>
          <div>${r.overtime_hours} hrs</div>
          <div class="muted small">+${fmt(r.overtime_pay)} (${r.overtime_multiplier}x)</div>
          <button class="btn btn-ghost btn-sm" style="margin-top:4px; padding:2px 7px; font-size:0.72rem;" onclick="window.__openOvertime(${r.employee_id})">+ Set OT</button>
        </td>
        <td>${fmt(r.bonus_total)}</td>
        <td style="color:${r.unpaid_deduction > 0 ? "#E34234" : "#5C6B61"}">-${fmt(r.unpaid_deduction)}</td>
        <td><strong>${fmt(r.net_pay)}</strong></td>
        <td>
          <div style="display:flex; gap:5px;">
            <button class="btn btn-ghost btn-sm" onclick="window.__openAtt(${r.employee_id})">Attend/OT</button>
            <button class="btn btn-primary btn-sm" onclick="window.__openPayslip(${r.employee_id})">Payslip</button>
            <button class="btn btn-ghost btn-sm" onclick="window.__editEmp(${r.employee_id})">Edit</button>
            <button class="btn btn-danger btn-sm" onclick="window.__delEmp(${r.employee_id})">&times;</button>
          </div>
        </td>
      </tr>
    `
      )
      .join("");
  }

  function renderCharts(charts) {
    if (charts.breakdown) document.getElementById("chart-breakdown").src = charts.breakdown;
    if (charts.mix) document.getElementById("chart-mix").src = charts.mix;
    if (charts.trend) document.getElementById("chart-trend").src = charts.trend;
  }

  function renderInsights(insights) {
    const el = document.getElementById("ai-insights");
    el.innerHTML = insights
      .map(
        (ins) => `
      <div class="insight-item">
        <strong>${ins.title}</strong>
        <div class="muted">${ins.detail}</div>
      </div>
    `
      )
      .join("");
  }

  function renderBonuses(bonuses) {
    const el = document.getElementById("bonus-list");
    if (!bonuses.length) {
      el.innerHTML = `<div class="muted small">No bonuses recorded for ${state.month}.</div>`;
      return;
    }
    el.innerHTML = bonuses
      .map(
        (b) => `
      <div class="bonus-row">
        <div>
          <strong>${escapeHtml(b.full_name)}</strong>
          <div class="muted small">${escapeHtml(b.title)}</div>
        </div>
        <div style="display:flex; align-items:center; gap:8px;">
          <strong>${fmt(b.amount)}</strong>
          <button class="btn btn-danger btn-sm" onclick="window.__delBonus(${b.id})">&times;</button>
        </div>
      </div>
    `
      )
      .join("");
  }

  function renderHistory(history) {
    const el = document.getElementById("history-list");
    if (!history.length) {
      el.innerHTML = `<div class="muted small">Click "One-Click Payroll" to generate your first run.</div>`;
      return;
    }
    el.innerHTML = history
      .slice()
      .reverse()
      .map(
        (h) => `
      <div class="bonus-row">
        <div>
          <strong>${h.month}</strong>
          <div class="muted small">${h.employee_count} workers &bull; ${h.status}</div>
        </div>
        <strong>${fmt(h.total_net)}</strong>
      </div>
    `
      )
      .join("");
  }

  // Employee CRUD
  document.getElementById("add-emp-btn").addEventListener("click", () => {
    document.getElementById("emp-modal-title").textContent = "Add Worker";
    document.getElementById("emp-form").reset();
    document.getElementById("emp-id").value = "";
    document.getElementById("emp-days").value = 22;
    document.getElementById("emp-ot-mult").value = 1.5;
    document.getElementById("emp-leave-quota").value = 12;
    openModal("emp-modal");
  });

  window.__editEmp = (id) => {
    const emp = state.employees.find((e) => e.employee_id === id);
    if (!emp) return;
    document.getElementById("emp-modal-title").textContent = `Edit ${emp.full_name}`;
    document.getElementById("emp-id").value = emp.employee_id;
    document.getElementById("emp-name").value = emp.full_name;
    document.getElementById("emp-role").value = emp.role;
    document.getElementById("emp-email").value = emp.email || "";
    document.getElementById("emp-phone").value = "";
    document.getElementById("emp-salary").value = emp.monthly_salary;
    document.getElementById("emp-days").value = emp.working_days;
    document.getElementById("emp-ot-mult").value = emp.overtime_multiplier;
    document.getElementById("emp-leave-quota").value = emp.paid_leave_quota;
    openModal("emp-modal");
  };

  window.__delEmp = async (id) => {
    if (!confirm("Remove this worker from active payroll?")) return;
    try {
      await api(`/api/employees/${id}`, { method: "DELETE" });
      showToast("Worker removed from active roster.");
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  };

  document.getElementById("emp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = document.getElementById("emp-id").value;
    const payload = {
      full_name: document.getElementById("emp-name").value,
      role: document.getElementById("emp-role").value,
      email: document.getElementById("emp-email").value,
      phone: document.getElementById("emp-phone").value,
      monthly_salary: Number(document.getElementById("emp-salary").value),
      working_days_per_month: Number(document.getElementById("emp-days").value),
      overtime_multiplier: Number(document.getElementById("emp-ot-mult").value),
      paid_leave_quota: Number(document.getElementById("emp-leave-quota").value),
    };
    try {
      if (id) {
        await api(`/api/employees/${id}`, { method: "PUT", body: JSON.stringify(payload) });
        showToast("Worker updated.");
      } else {
        await api("/api/employees", { method: "POST", body: JSON.stringify(payload) });
        showToast("Worker added.");
      }
      closeModal("emp-modal");
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Attendance & Overtime Calculator Modal
  function updateAttPreview() {
    const emp = state.attTarget;
    if (!emp) return;
    const ul = Number(document.getElementById("att-unpaid-leave").value || 0);
    const ot = Number(document.getElementById("att-ot-hours").value || 0);
    const daily = emp.monthly_salary / emp.working_days;
    const hourly = daily / 8;
    const otPay = ot * hourly * emp.overtime_multiplier;
    const ded = ul * daily;
    document.getElementById("prev-ot-pay").textContent = fmt(otPay);
    document.getElementById("prev-unpaid-ded").textContent = `-${fmt(ded)}`;
  }

  ["att-unpaid-leave", "att-ot-hours"].forEach((id) => {
    document.getElementById(id)?.addEventListener("input", updateAttPreview);
  });

  window.__openAtt = (id) => {
    const emp = state.employees.find((e) => e.employee_id === id);
    if (!emp) return;
    state.attTarget = emp;
    document.getElementById("att-modal-title").textContent = `Attendance & OT — ${emp.full_name}`;
    document.getElementById("att-emp-id").value = emp.employee_id;
    document.getElementById("att-present").value = emp.present_days;
    document.getElementById("att-paid-leave").value = emp.paid_leave_days;
    document.getElementById("att-unpaid-leave").value = emp.unpaid_leave_days;
    document.getElementById("att-ot-hours").value = emp.overtime_hours;
    document.getElementById("att-notes").value = emp.notes || "";
    updateAttPreview();
    openModal("att-modal");
  };

  document.getElementById("att-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      employee_id: Number(document.getElementById("att-emp-id").value),
      month: state.month,
      present_days: Number(document.getElementById("att-present").value),
      paid_leave_days: Number(document.getElementById("att-paid-leave").value),
      unpaid_leave_days: Number(document.getElementById("att-unpaid-leave").value),
      overtime_hours: Number(document.getElementById("att-ot-hours").value),
      notes: document.getElementById("att-notes").value,
    };
    try {
      await api("/api/attendance", { method: "POST", body: JSON.stringify(payload) });
      closeModal("att-modal");
      showToast("Attendance & overtime saved.");
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("mark-all-present-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/attendance/mark-all-present", {
        method: "POST",
        body: JSON.stringify({ month: state.month }),
      });
      showToast(res.message);
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Quick Overtime Modal
  function updateOvertimeModalPreview() {
    const empId = Number(document.getElementById("ot-emp-id").value);
    const emp = state.employees.find((e) => e.employee_id === empId);
    if (!emp) return;
    const hrs = Number(document.getElementById("ot-hours-input").value || 0);
    const hourly = emp.monthly_salary / emp.working_days / 8;
    const otRate = hourly * emp.overtime_multiplier;
    document.getElementById("ot-rate-info").textContent = `${fmt(hourly)}/hr × ${emp.overtime_multiplier}x = ${fmt(otRate)}/hr`;
    document.getElementById("ot-pay-preview").textContent = fmt(hrs * otRate);
  }

  window.__openOvertime = (preselectId = null) => {
    if (!state.employees.length) {
      showToast("Add a worker first before logging overtime.", true);
      return;
    }
    const sel = document.getElementById("ot-emp-id");
    sel.innerHTML = state.employees
      .map((e) => `<option value="${e.employee_id}">${escapeHtml(e.full_name)} (${escapeHtml(e.emp_code)})</option>`)
      .join("");
    if (preselectId) sel.value = String(preselectId);
    const currentEmp = state.employees.find((e) => e.employee_id === Number(sel.value));
    document.getElementById("ot-hours-input").value = currentEmp ? currentEmp.overtime_hours : 0;
    document.getElementById("ot-notes-input").value = "";
    updateOvertimeModalPreview();
    openModal("ot-modal");
  };

  document.getElementById("log-ot-btn").addEventListener("click", () => window.__openOvertime());
  document.getElementById("ot-emp-id").addEventListener("change", () => {
    const emp = state.employees.find((e) => e.employee_id === Number(document.getElementById("ot-emp-id").value));
    if (emp) document.getElementById("ot-hours-input").value = emp.overtime_hours;
    updateOvertimeModalPreview();
  });
  document.getElementById("ot-hours-input").addEventListener("input", updateOvertimeModalPreview);

  document.getElementById("ot-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      employee_id: Number(document.getElementById("ot-emp-id").value),
      month: state.month,
      overtime_hours: Number(document.getElementById("ot-hours-input").value),
      notes: document.getElementById("ot-notes-input").value,
    };
    try {
      const res = await api("/api/overtime", { method: "POST", body: JSON.stringify(payload) });
      closeModal("ot-modal");
      showToast(res.message);
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Festival Bonuses
  function openBonusModal() {
    const sel = document.getElementById("bonus-emp-id");
    sel.innerHTML =
      `<option value="all">Entire Tiny Team (All Active Workers)</option>` +
      state.employees.map((e) => `<option value="${e.employee_id}">${e.full_name} (${e.emp_code})</option>`).join("");
    document.getElementById("bonus-title").value = "Festival Bonus";
    document.getElementById("bonus-amount").value = "";
    openModal("bonus-modal");
  }

  document.getElementById("add-bonus-btn").addEventListener("click", openBonusModal);
  document.getElementById("add-bonus-side-btn").addEventListener("click", openBonusModal);

  document.getElementById("bonus-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      employee_id: document.getElementById("bonus-emp-id").value,
      month: state.month,
      title: document.getElementById("bonus-title").value,
      amount: Number(document.getElementById("bonus-amount").value),
    };
    try {
      const res = await api("/api/bonuses", { method: "POST", body: JSON.stringify(payload) });
      closeModal("bonus-modal");
      showToast(res.message);
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  window.__delBonus = async (id) => {
    try {
      await api(`/api/bonuses/${id}`, { method: "DELETE" });
      showToast("Bonus removed.");
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  };

  // One-Click Payroll
  document.getElementById("one-click-payroll-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/payroll/run", {
        method: "POST",
        body: JSON.stringify({ month: state.month }),
      });
      showToast(res.message);
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // 3D Payslip Preview & PDF Download
  window.__openPayslip = (id) => {
    const emp = state.employees.find((e) => e.employee_id === id);
    if (!emp) return;
    document.getElementById("payslip-modal-title").textContent = `3D Payslip — ${emp.full_name} (${state.month})`;
    document.getElementById("payslip-preview-body").innerHTML = `
      <div class="payslip-line"><span>Employee</span><strong>${emp.full_name} (${emp.emp_code})</strong></div>
      <div class="payslip-line"><span>Attendance</span><span>${emp.present_days}P / ${emp.paid_leave_days}PL / ${emp.effective_unpaid_days}UL</span></div>
      <div class="payslip-line"><span>Base Monthly Salary</span><span>${fmt(emp.monthly_salary)}</span></div>
      <div class="payslip-line"><span>Overtime (${emp.overtime_hours} hrs @ ${emp.overtime_multiplier}x)</span><span>+${fmt(emp.overtime_pay)}</span></div>
      <div class="payslip-line"><span>Festival Bonus (${emp.bonus_titles})</span><span>+${fmt(emp.bonus_total)}</span></div>
      <div class="payslip-line"><span>Unpaid Leave Deduction</span><span style="color:#E34234">-${fmt(emp.unpaid_deduction)}</span></div>
      <div class="payslip-net"><span>Net Payable</span><span>${fmt(emp.net_pay)}</span></div>
    `;
    document.getElementById("download-pdf-link").href = `/api/payslips/${emp.employee_id}/pdf?month=${encodeURIComponent(state.month)}`;
    openModal("payslip-modal");
    initTiltCards();
  };

  // AI Copilot
  async function askAI(question) {
    const ansEl = document.getElementById("ai-answer");
    ansEl.style.display = "block";
    ansEl.textContent = "Analyzing Pandas payroll table...";
    try {
      const res = await api("/api/ai/ask", {
        method: "POST",
        body: JSON.stringify({ month: state.month, question }),
      });
      ansEl.textContent = res.answer;
    } catch (err) {
      ansEl.textContent = err.message;
    }
  }

  document.getElementById("ai-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = document.getElementById("ai-question").value.trim();
    if (q) askAI(q);
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.getElementById("ai-question").value = chip.dataset.q;
      askAI(chip.dataset.q);
    });
  });

  document.getElementById("month-picker").addEventListener("change", loadOverview);

  // Security Center (2FA, Encrypted Backups, Restore Tests, Audit Logs)
  async function loadSecurityCenter() {
    const data = await api("/api/security/status");
    const badge = document.getElementById("sec-2fa-badge");
    const controls = document.getElementById("sec-2fa-controls");
    const setupBox = document.getElementById("sec-2fa-setup-box");
    setupBox.style.display = "none";

    if (data.totp_enabled) {
      badge.textContent = "Enabled (TOTP)";
      badge.className = "badge badge-emerald";
      controls.innerHTML = `<button class="btn btn-danger btn-sm" id="sec-disable-2fa-btn">Disable 2FA</button>`;
      document.getElementById("sec-disable-2fa-btn").addEventListener("click", async () => {
        try {
          const res = await api("/api/security/2fa/disable", { method: "POST" });
          showToast(res.message);
          await loadSecurityCenter();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    } else {
      badge.textContent = "Not Enabled";
      badge.className = "badge badge-amber";
      controls.innerHTML = `<button class="btn btn-primary btn-sm" id="sec-setup-2fa-btn">Set Up 2FA</button>`;
      document.getElementById("sec-setup-2fa-btn").addEventListener("click", async () => {
        try {
          const res = await api("/api/security/2fa/setup", { method: "POST" });
          document.getElementById("sec-2fa-secret").textContent = res.secret;
          setupBox.style.display = "block";
        } catch (err) {
          showToast(err.message, true);
        }
      });
    }

    const backupsEl = document.getElementById("sec-backups-list");
    if (!data.backups.length) {
      backupsEl.innerHTML = `<div class="muted small">No encrypted backups yet.</div>`;
    } else {
      backupsEl.innerHTML = data.backups
        .slice(0, 5)
        .map(
          (b) => `
        <div class="bonus-row">
          <div>
            <strong>${escapeHtml(b.filename)}</strong>
            <div class="muted small">${(b.size_bytes / 1024).toFixed(1)} KB &bull; Encrypted (.enc)</div>
          </div>
          <a class="btn btn-ghost btn-sm" href="/api/security/backups/${encodeURIComponent(b.filename)}">Download</a>
        </div>
      `
        )
        .join("");
    }

    const auditEl = document.getElementById("sec-audit-list");
    if (!data.audit_logs.length) {
      auditEl.innerHTML = `<div class="muted small">No security events logged yet.</div>`;
    } else {
      auditEl.innerHTML = data.audit_logs
        .map(
          (l) => `
        <div class="bonus-row">
          <div>
            <strong>${escapeHtml(l.event_type)}</strong>
            <div class="muted small">${escapeHtml(l.detail)}</div>
          </div>
          <span class="muted small">${escapeHtml(l.ip_address || "")}</span>
        </div>
      `
        )
        .join("");
    }
  }

  document.getElementById("security-center-btn").addEventListener("click", async () => {
    openModal("security-modal");
    try {
      await loadSecurityCenter();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("sec-2fa-enable-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const code = document.getElementById("sec-2fa-code").value.trim();
      const res = await api("/api/security/2fa/enable", {
        method: "POST",
        body: JSON.stringify({ code }),
      });
      showToast(res.message);
      document.getElementById("sec-2fa-code").value = "";
      await loadSecurityCenter();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("sec-create-backup-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/security/backups/create", { method: "POST" });
      showToast(res.message);
      await loadSecurityCenter();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("sec-test-restore-btn").addEventListener("click", async () => {
    const out = document.getElementById("sec-restore-result");
    out.style.display = "block";
    out.textContent = "Decrypting and verifying SQLite backup integrity...";
    try {
      const res = await api("/api/security/backups/test-restore", {
        method: "POST",
        body: JSON.stringify({}),
      });
      const r = res.report;
      out.textContent = `Restore Test ${r.ok ? "PASSED" : "FAILED"} (${r.filename}): integrity=${r.integrity_check}, users=${r.users_count}, employees=${r.employees_count}`;
      showToast(res.message);
      await loadSecurityCenter();
    } catch (err) {
      out.textContent = err.message;
      showToast(err.message, true);
    }
  });

  initTiltCards();
  loadOverview().catch((err) => showToast(err.message, true));
})();
