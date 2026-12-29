# Design.md — UI/UX Design Guidelines

## 1. Brand Identity
- **Product Name**: TinyPay AI Payroll
- **Logo Mark**: 3D tilted rounded square (`.logo-cube`, `TP`) in Deep Sage Green with Warm Ivory text.
- **Tone**: Calm, trustworthy, modern Indian fintech aesthetic—clean frosted surfaces paired with high-clarity action highlights and subtle interactive 3D depth.

---

## 2. Color Palette
All colors are defined as CSS custom properties in `payroll_app/static/css/styles.css`:
- **Deep Sage Green (`#4B5A50`)** — `--primary`: Primary buttons, headings, table accents, footer/header highlights, PDF header bars, and chart base bars.
- **Warm Ivory (`#F1EEE3` / `#FAF8F2`)** — `--bg` / `--ivory`: Page canvas, frosted glassmorphic cards (`rgba(255, 253, 247, 0.82)`), input fields, and chart backgrounds.
- **Vibrant Vermillion Red (`#E34234`)** — `--vermillion`: Focal **One-Click Payroll** CTA, live status pulse dot, unpaid leave/LOP deductions, error alerts, and festival bonus chart highlights.
- **Supporting Neutrals & Semantics**:
  - Text Ink: `#242E27` (`--text`) | Muted Sage: `#5C6B61` (`--muted`)
  - Success Sage-Emerald: `#3D6B52` (`--emerald`)
  - Warning Amber: `#A67532` (`--amber`)

---

## 3. Typography
- **Font Stack**: `"Inter", "Segoe UI", system-ui, -apple-system, sans-serif`
- **Hierarchy**:
  - Page Titles (`h1`): `1.2rem`–`1.55rem`, bold (`-0.02em` tracking)
  - Section Headers (`h2`): `1.05rem`, bold
  - KPI Values (`.kpi-value`): `1.75rem`, weight `800`
  - Labels & Table Headers: `0.74rem`–`0.8rem`, uppercase (`0.05em`–`0.06em` tracking)
  - Currency: Always formatted in Indian Rupees (`₹` in UI/WhatsApp, `Rs.` in ReportLab PDFs/Matplotlib) using `en-IN` locale grouping.

---

## 4. Spacing System
- **Container Max Width**: `1480px` (`.app-shell`), `20px 24px 60px` outer padding.
- **Card & Panel Radius**: `16px`–`22px` (`--radius: 16px`), modal cards `20px`, inputs `10px`, badges `999px` (pill).
- **Grid Gaps**: `20px` between main layout columns, `16px` between KPI cards, `12px`–`14px` inside forms.

---

## 5. Buttons
- `.btn-primary`: Deep Sage gradient (`#4B5A50` -> `#3A473E`) with Warm Ivory text (`#F1EEE3`).
- `.btn-accent`: Vibrant Vermillion gradient (`#E34234` -> `#C42F22`) with Warm Ivory text for hero actions (**One-Click Payroll**, **WhatsApp**, **Apply Bonus**).
- `.btn-ghost`: Frosted ivory background with subtle sage border for secondary actions.
- `.btn-danger`: Soft vermillion tint (`rgba(227, 66, 52, 0.12)`) for destructive actions.

---

## 6. Cards
- **3D Tilt KPI Cards** (`.kpi-card.tilt-3d`): Frosted glass (`backdrop-filter: blur(16px)`), subtle cursor-tracking specular sheen (`--mx`, `--my`), and `perspective(900px) rotateX/rotateY` depth.
- **3D Payslip & Preview Cards** (`.payslip-3d-card`): Warm Ivory gradient with dashed dividers and a solid Deep Sage Net Take-Home bar.

---

## 7. Navigation
- **Topbar** (`.topbar` with `position: relative; z-index: 40` so `.notif-dropdown` at `z-index: 200` layers cleanly above KPI cards and panels): Sticky-feel rounded glass header containing brand logo, workspace title, worker cap badge, month picker, **One-Click Payroll**, **⚖️ Statutory Setup** *(Company only)*, **🛡️ Admin** *(admins only)*, **🔔 Alerts** dropdown, **🔒 Security**, CSV exports, and **Sign Out**.
- **Footer** (`.site-footer`): 3-column layout branded for **TinyPay AI Payroll / Pragyan Solutions** (hiding user's workspace company name), Product Numbers & Capabilities, Contact Us + social pills (LinkedIn, X, Instagram `@pragyansolutions`), and bottom line `© 2026 TinyPay AI Payroll • Company: Pragyan Solutions` with links (`Dashboard`, `Admin Panel`, `FAQ`, `Contact Us`, `Privacy Policy`, `Terms & Conditions`, `Cookie Settings`).

---

## 8. Dashboard Layout
- **KPI Row**: 4-column responsive grid (`Net Take-Home Payroll`, `Employer Cost & Gratuity`, `Statutory & LOP Deductions`, `Overtime & Bonuses`).
- **Main Grid**: `minmax(0, 1fr) 330px` (prevents wide tables from pushing the right sidebar off-screen):
  - **Left Column**: 6-column Team Payroll table (`Worker`, `Base & Bonus`, `Attendance & Leave`, `Overtime`, `Net Pay`, `Actions`) + Charts & Reports panel.
  - **Right Sidebar**: AI Payroll Copilot, Festival Bonuses list, and Recent Payroll Runs.

---

## 9. Responsive Design
- Breakpoint at `max-width: 1120px` collapses `.main-grid` to a single column (`minmax(0, 1fr)`).
- Breakpoint at `max-width: 900px` stacks `.site-footer-grid` into 1 column.
- Table cells use `white-space: normal` and a compact 2-column `.table-actions` grid to minimize horizontal scrolling.

---

## 10. Animations
- **Three.js Background** (`three_bg.js`): Smooth floating wireframe/solid 3D icosahedron, torus, and octahedron reacting gently to cursor parallax.
- **CSS Micro-interactions**: `pulse` animation on `.pulse-dot`, `modalIn` 3D perspective entrance on `.modal-card`, and `translateY(-1px)` hover lift on buttons and social pills.

---

## 11. Accessibility
- Native `hidden` attribute + `role="dialog"` and `aria-live="polite"` on `#cookie-banner` to prevent FOUC and support screen readers.
- Semantic `<header>`, `<main>`, `<aside>`, `<nav>`, `<article>`, and `<footer>` landmarks.
- High-contrast `#242E27` ink on `#F1EEE3` / `#FAF8F2` ivory surfaces and `aria-hidden="true"` on the decorative `#bg-canvas`.
