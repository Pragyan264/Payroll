(function () {
  const STORAGE_KEY = "tinypay_cookie_consent";
  const banner = document.getElementById("cookie-banner");
  if (!banner) return;

  function showBanner() {
    banner.hidden = false;
    banner.classList.add("show");
  }

  function hideBanner() {
    banner.classList.remove("show");
    banner.hidden = true;
  }

  if (!localStorage.getItem(STORAGE_KEY)) {
    showBanner();
  } else {
    hideBanner();
  }

  function saveConsent(choice) {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ choice, savedAt: new Date().toISOString() })
    );
    hideBanner();
  }

  document.getElementById("cookie-essential-btn")?.addEventListener("click", () => saveConsent("essential"));
  document.getElementById("cookie-accept-btn")?.addEventListener("click", () => saveConsent("all"));
  window.__reopenCookieBanner = showBanner;
})();
