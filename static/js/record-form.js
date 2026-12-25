/**
 * The record form, for a record typed in and for one being edited.
 *
 * A second press while the form is on its way would send it again.
 * A page the browser shows again from its history comes back as it
 * was left, so the button is let go there.
 */
(function () {
  const button = document.querySelector("#record-form button[type='submit']");
  document.getElementById("record-form").addEventListener("submit", function () {
    button.disabled = true;
  });
  window.addEventListener("pageshow", function () {
    button.disabled = false;
  });
})();
