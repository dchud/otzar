/**
 * Says so when the server does not do what a person asked.
 *
 * htmx drops an answer that is an error, and a request whose connection
 * was lost has none. Either way the page would go back to how it was,
 * and a search that failed would look like one that was never made.
 *
 * A list that refreshes itself is left alone: nobody asked for that
 * request, and the next is seconds away. So is a form marked
 * `data-says-why`, which shows the reason itself.
 */
(function () {
  const notice = document.getElementById("no-answer");
  const text = notice.querySelector("span");

  function asked(event) {
    const element = event.detail.elt;
    const trigger = element.getAttribute("hx-trigger") || "";
    return !/\bevery\b/.test(trigger) && !element.closest("[data-says-why]");
  }

  function say(event, words) {
    if (!asked(event)) return;
    text.textContent = words;
    notice.hidden = false;
  }

  document.addEventListener("htmx:sendError", function (event) {
    say(event, "No answer from the server. Check the connection and try again.");
  });

  document.addEventListener("htmx:responseError", function (event) {
    say(
      event,
      event.detail.xhr.status >= 500
        ? "Something went wrong on the server. Try again."
        : "The server turned this down. Reload the page and try again."
    );
  });

  document.addEventListener("htmx:beforeRequest", function (event) {
    if (asked(event)) notice.hidden = true;
  });

  notice.querySelector("button").addEventListener("click", function () {
    notice.hidden = true;
  });
})();
