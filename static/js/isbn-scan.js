/**
 * The ISBN page's own behaviour, on a computer and on a phone signed in
 * by the code. The camera is barcode-scan.js.
 *
 * - The message shown while an ISBN is looked up names the ISBN.
 * - On a phone, once a scan has been sent, the ISBN field is cleared
 *   and the camera starts again for the next book.
 * - On a computer, the list of scans to review tells the server which
 *   scans it shows, so that the poll sends only new ones, and drops
 *   those the answer says are no longer waiting.
 */
(function () {
  // Name the ISBN being looked up in the message shown meanwhile.
  document.body.addEventListener("htmx:beforeRequest", function (e) {
    const input = document.getElementById("isbn-input");
    if (!input || !input.value || !e.detail.elt.contains(input)) return;
    document.querySelectorAll(".search-isbn-display").forEach(function (el) {
      el.textContent = "ISBN " + input.value;
    });
  });

  // Start the camera again after a scan is sent from a phone. Only a
  // phone's answer carries #phone-scan-result.
  document.addEventListener("htmx:afterSwap", function (e) {
    if (
      e.detail.target.id === "results" &&
      document.getElementById("phone-scan-result")
    ) {
      // Clear the ISBN input for the next scan.
      const input = document.getElementById("isbn-input");
      if (input) input.value = "";
      // Re-start scanning after a brief pause.
      setTimeout(function () {
        const btn = document.getElementById("start-scan-btn");
        if (btn && !btn.classList.contains("hidden")) btn.click();
      }, 1500);
    }
  });

  document.body.addEventListener("htmx:configRequest", function (e) {
    if (e.detail.elt.id !== "scan-poll") return;
    const seen = Array.from(
      document.querySelectorAll('#scan-poll > article[id^="scan-"]'),
      (row) => row.id.slice("scan-".length)
    );
    if (seen.length) e.detail.parameters.seen = seen.join(",");
  });

  document.body.addEventListener("htmx:afterRequest", function (e) {
    if (e.detail.elt.id !== "scan-poll") return;
    const list = e.detail.elt;
    const pending = e.detail.xhr.getResponseHeader("X-Scans-Pending");
    if (pending !== null) {
      const still = new Set(pending.split(",").filter(Boolean));
      list
        .querySelectorAll(':scope > article[id^="scan-"]')
        .forEach(function (row) {
          if (!still.has(row.id.slice("scan-".length))) row.remove();
        });
    }
    const any = list.querySelector("article") !== null;
    document.getElementById("no-scans").hidden = any;
    document.getElementById("scans-note").hidden = !any;
  });
})();
