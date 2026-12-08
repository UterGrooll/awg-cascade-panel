const createDevice = document.getElementById("create-device");
const openCreateDevice = document.getElementById("open-create-device");
openCreateDevice.addEventListener("click", () => createDevice.showModal());
createDevice.addEventListener("close", () => openCreateDevice.focus());
document.getElementById("cancel-create-device").addEventListener("click", () => createDevice.close());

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
        if (id === "client-list") {
          const expanded = new Set(Array.from(current.querySelectorAll(".traffic-details[open]"), node => node.id));
          for (const details of incoming.querySelectorAll(".traffic-details")) {
            details.open = expanded.has(details.id);
          }
        }
        current.replaceWith(incoming);
      }
    }
  } catch {
    // Keep the last reading visible while the dashboard cannot be reached.
  }
}

window.setInterval(updateDashboard, 15000);
