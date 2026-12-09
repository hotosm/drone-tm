import { Workbox } from "workbox-window";

const UPDATE_CHECK_MS = 60 * 60 * 1000;

export async function registerPwa(): Promise<void> {
  if (!("serviceWorker" in navigator) || !import.meta.env.PROD) return;
  const wb = new Workbox("./sw.js", { scope: "./" });
  wb.addEventListener("waiting", () =>
    showUpdateToast(() => {
      // Another tab may have activated it already
      if (!registration?.waiting) return window.location.reload();
      wb.addEventListener("controlling", () => window.location.reload());
      wb.messageSkipWaiting();
    }),
  );
  const registration = await wb.register();
  // Fails when offline, the next tick retries
  setInterval(() => registration?.update().catch(() => {}), UPDATE_CHECK_MS);
}

function showUpdateToast(reload: () => void): void {
  if (document.querySelector(".pwa-update")) return;
  const host = document.createElement("div");
  host.className = "toasts";
  host.innerHTML = `
    <wa-callout variant="brand" appearance="filled" size="s" class="toast pwa-update">
      <span>A new version is available.</span>
      <wa-button size="s" variant="brand" data-action="reload">Reload</wa-button>
      <wa-button size="s" appearance="plain" data-action="later">Later</wa-button>
    </wa-callout>`;
  host.querySelector('[data-action="reload"]')!.addEventListener("click", reload);
  host.querySelector('[data-action="later"]')!.addEventListener("click", () => host.remove());
  document.body.append(host);
}
