/**
 * A list with a preview beside it. On a screen wide enough to have the
 * preview, a plain click on a row shows it there; on any other, and for
 * a click that asks for a new tab, the row is the link it looks like.
 *
 * A row picked from the keyboard, or by a screen reader, takes the focus
 * to the preview's heading, which is read out and has the preview's
 * links after it. Escape there goes back to the row.
 *
 * Loaded without `defer`, so that this function exists by the time
 * Alpine starts.
 */
function previewList(selected) {
  return {
    selected,
    wide: false,

    init() {
      const query = window.matchMedia("(min-width: 68.75rem)");
      this.wide = query.matches;
      query.addEventListener("change", (event) => {
        this.wide = event.matches;
      });
    },

    isPicked(link) {
      return this.wide && this.selected === link.dataset.value;
    },

    show(event, link) {
      const plain =
        event.button === 0 &&
        !event.metaKey &&
        !event.ctrlKey &&
        !event.shiftKey &&
        !event.altKey;
      if (!this.wide || !plain) return;
      event.preventDefault();
      this.selected = link.dataset.value;
      const before = previewHeading();
      const shown = htmx.ajax("GET", link.dataset.previewUrl, {
        target: "#preview",
        swap: "innerHTML",
      });
      // A click that comes from a key has no count of mouse presses.
      if (event.detail === 0) {
        shown.then(() => {
          const heading = previewHeading();
          if (heading !== before && this.isPicked(link)) heading?.focus();
        });
      }
      const url = new URL(window.location.href);
      url.searchParams.set("selected", this.selected);
      window.history.replaceState(null, "", url);
    },
  };
}

function previewHeading() {
  return document.getElementById("preview-title");
}

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !event.target.closest("#preview")) return;
  document.querySelector("a[data-preview-url][aria-current]")?.focus();
});

/* In a row that scrolls sideways, brings the current link into view,
   without moving the page. */
function showCurrent(row) {
  const link = row.querySelector("[aria-current]");
  if (!link) return;
  const middle = (box) => box.left + box.width / 2;
  row.scrollLeft +=
    middle(link.getBoundingClientRect()) - middle(row.getBoundingClientRect());
}
