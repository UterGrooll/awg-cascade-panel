async function updateDashboard() {
  if (document.visibilityState !== "visible") return;
  try {
    const response = await fetch(window.location.pathname, {cache: "no-store"});
    if (response.redirected) {
      window.location.assign(response.url);
      return;
    }
    if (!response.ok) return;
    const fresh = new DOMParser().parseFromString(await response.text(), "text/html");
    for (const id of ["network-state", "client-list", "client-updated"]) {
      const current = document.getElementById(id);
      const incoming = fresh.getElementById(id);
      if (current && incoming && !current.contains(document.activeElement)) {
        current.replaceWith(incoming);
      }
    }
  } catch {
    // Keep the last reading visible while the dashboard cannot be reached.
  }
}

window.setInterval(updateDashboard, 15000);
