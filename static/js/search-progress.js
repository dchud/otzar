/**
 * Shows what each catalog has said while a search of the catalogs runs.
 *
 * A form marked data-search-progress names, as its value, the list to
 * fill: one drawn with the page, which names the catalogs the search
 * asks first. The form sends a token it makes up with its search, and
 * the search records under that token each catalog as it is asked and
 * as it answers. While the form waits for its answer, this asks the
 * server for that record once a second and puts it in place of the
 * list. It stops when the answer comes, or when none does, and the
 * next search starts again from the list as drawn.
 */
(function () {
  const address = document.currentScript.dataset.address;
  const EVERY = 1000;
  // Longer than any search runs: a page left open stops asking.
  const LONGEST = 5 * 60 * 1000;
  const running = new WeakMap();

  function makeToken() {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, function (b) {
      return b.toString(16).padStart(2, "0");
    }).join("");
  }

  function searches(element) {
    return element instanceof Element && element.hasAttribute("data-search-progress");
  }

  function stop(form) {
    const search = running.get(form);
    if (!search) return;
    clearInterval(search.timer);
    running.delete(form);
  }

  document.addEventListener("htmx:configRequest", function (event) {
    const form = event.detail.elt;
    if (!searches(form)) return;
    stop(form);
    const token = makeToken();
    event.detail.parameters.progress = token;
    running.set(form, { token: token, timer: null });
  });

  document.addEventListener("htmx:beforeRequest", function (event) {
    const form = event.detail.elt;
    const search = running.get(form);
    if (!search) return;
    const list = document.querySelector(form.dataset.searchProgress);
    if (!list) return;
    if (list.dataset.drawn === undefined) list.dataset.drawn = list.innerHTML;
    list.innerHTML = list.dataset.drawn;

    const started = Date.now();
    let shown = "";
    let asking = false;
    search.timer = setInterval(async function () {
      if (!list.isConnected || Date.now() - started > LONGEST) {
        stop(form);
        return;
      }
      if (asking) return;
      asking = true;
      try {
        const answer = await fetch(
          address + "?progress=" + encodeURIComponent(search.token),
          { credentials: "same-origin" }
        );
        // An answer that comes after the search's own is left unshown.
        if (answer.status === 200 && running.get(form) === search) {
          const html = await answer.text();
          if (html !== shown) {
            shown = html;
            list.innerHTML = html;
          }
        }
      } catch (_) {
        // The next try is a second away.
      } finally {
        asking = false;
      }
    }, EVERY);
  });

  document.addEventListener("htmx:afterRequest", function (event) {
    if (searches(event.detail.elt)) stop(event.detail.elt);
  });
})();
