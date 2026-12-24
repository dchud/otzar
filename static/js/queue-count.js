/**
 * Keeps every Queue badge on the page in step with the queue.
 *
 * The badges are counted when the page is drawn. Every htmx answer to a
 * signed-in cataloger carries the queue's count in X-Queue-Count, and
 * the lists on the ingest screens ask the server every few seconds, so
 * a scan sent from a phone, or one read, added or discarded, changes
 * the badges without the page being loaded again.
 *
 * A badge marked data-hide-at-zero is hidden and empty at zero, and a
 * link marked data-queue-link, whose value is its label, says in its
 * name how many scans are waiting, as the server draws them.
 */
(function () {
  document.addEventListener("htmx:afterRequest", function (event) {
    const xhr = event.detail.xhr;
    const value = xhr ? xhr.getResponseHeader("X-Queue-Count") : null;
    if (!value || !/^\d+$/.test(value)) return;
    const count = Number(value);

    document.querySelectorAll("[data-queue-count]").forEach(function (badge) {
      const hides = badge.hasAttribute("data-hide-at-zero");
      badge.textContent = hides && count === 0 ? "" : String(count);
      if (hides) badge.hidden = count === 0;
    });

    document.querySelectorAll("[data-queue-link]").forEach(function (link) {
      if (count) {
        link.setAttribute(
          "aria-label",
          link.dataset.queueLink + ", " + count + " waiting"
        );
      } else {
        link.removeAttribute("aria-label");
      }
    });
  });
})();
