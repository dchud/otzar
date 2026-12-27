/**
 * The title page screen's behaviour, on a computer and on a phone
 * signed in by the code: sending a photo, keeping the list of photos in
 * step with the reading open above it, and timing a catalog search.
 * What is read from a photo arrives as an htmx partial, and a script
 * inside a partial does not run under the Content-Security-Policy, so
 * everything the partial needs is here, listening on the page.
 */
(function () {
  // --- Sending a photo ---

  const input = document.getElementById("image-input");
  const captureError = document.getElementById("capture-error");
  const form = document.getElementById("title-page-form");
  const MAX_DIM = 1500;

  function showError(message) {
    captureError.textContent = message;
    captureError.classList.remove("hidden");
  }

  function clearError() {
    captureError.textContent = "";
    captureError.classList.add("hidden");
  }

  // A browser that cannot decode the file cannot resize it either, and
  // the resize only saves bandwidth, so JPEG goes up as it is. Anything
  // else is refused: the reading service is told image/jpeg for
  // whatever it is handed, and the stored filename says .jpg to match.
  function isJpeg(file) {
    return file.type
      ? file.type === "image/jpeg"
      : /\.jpe?g$/i.test(file.name);
  }

  // imageOrientation: 'from-image' applies any EXIF rotation tag while
  // decoding, so a landscape phone shot lands as actual landscape pixels
  // instead of a sideways portrait blob.
  input.addEventListener("change", async function () {
    clearError();
    const file = this.files[0];
    if (!file) return;
    let bitmap;
    try {
      bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    } catch (err) {
      console.error("Image decode failed:", err);
      if (isJpeg(file)) {
        showError(
          "This browser could not read the image, so it is sent as " +
          "taken, at full size."
        );
        form.requestSubmit();
      } else {
        showError(
          "This browser could not read the image. Take the photo " +
          "again, or choose a JPEG."
        );
        input.value = "";
      }
      return;
    }
    let w = bitmap.width;
    let h = bitmap.height;
    if (w > MAX_DIM || h > MAX_DIM) {
      const scale = MAX_DIM / Math.max(w, h);
      w = Math.round(w * scale);
      h = Math.round(h * scale);
    }
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(bitmap, 0, 0, w, h);
    bitmap.close();
    canvas.toBlob(function (blob) {
      const resizedFile = new File([blob], file.name, { type: "image/jpeg" });
      const dt = new DataTransfer();
      dt.items.add(resizedFile);
      input.files = dt.files;
      form.requestSubmit();
    }, "image/jpeg", 0.85);
  });

  // Clear the form once the photo is sent, so the next can be taken at
  // once. A refused photo is cleared too, and the reason stays on screen.
  form.addEventListener("htmx:afterRequest", function (e) {
    const status = e.detail.xhr.status;
    if (!e.detail.successful && status !== 422 && status !== 413) {
      showError("The photo was not sent. Try again.");
      return;
    }
    input.value = "";
    if (status === 422) {
      showError(e.detail.xhr.responseText);
    } else if (status === 413) {
      showError("This photograph is too large to send.");
    } else {
      clearError();
    }
  });

  // --- The list of photos and the reading above it ---

  // When what was read from a photo opens above the list, it scrolls
  // into view, so the person does not have to hunt for it after
  // choosing a photo deep in the list.
  // A poll swap while a photo is being read would replace its row,
  // re-enabling its Read button under the spinner and inviting a second
  // call to the reading service. Hold the poll until the reading
  // settles.
  // htmx drops 4xx bodies rather than swapping them, so a 409 -- the
  // other device already reading the photo, or a photo discarded
  // underneath this one -- or a 429 -- today's limit reached -- reached
  // the user as nothing at all: the button re-enabled itself and the
  // pane stayed empty. These responses carry a rendered explanation, so
  // let them through.
  document.body.addEventListener("htmx:beforeSwap", function (e) {
    if (e.detail.xhr.status === 409 || e.detail.xhr.status === 429) {
      e.detail.shouldSwap = true;
      e.detail.isError = false;
    }
  });

  let ocrInFlight = false;
  document.body.addEventListener("htmx:beforeRequest", function (e) {
    const path = (e.detail.requestConfig && e.detail.requestConfig.path) || "";
    if (path.indexOf("/ocr/") !== -1) {
      ocrInFlight = true;
    } else if (ocrInFlight && e.detail.elt.id === "title-page-results") {
      // The list's own request. A photo's upload is answered into the
      // list too, and goes ahead.
      e.preventDefault();
    }
  });
  // Whatever changes above the list -- a reading opened, read again or
  // discarded -- the list is asked for again once the request is over,
  // so the row it concerns does not offer to read the photo a second
  // time while the next poll is seconds away.
  document.body.addEventListener("htmx:afterRequest", function (e) {
    const path = (e.detail.requestConfig && e.detail.requestConfig.path) || "";
    if (path.indexOf("/ocr/") !== -1) ocrInFlight = false;
    if (e.detail.target && e.detail.target.id === "title-page-metadata") {
      htmx.trigger("#title-page-results", "refresh-list");
    }
  });

  document.body.addEventListener("htmx:afterSwap", function (e) {
    if (e.detail.target.id === "title-page-metadata" && e.detail.target.children.length > 0) {
      e.detail.target.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  });

  // The list marks the photo whose reading is open above it.
  document.body.addEventListener("htmx:configRequest", function (e) {
    if (e.detail.target.id !== "title-page-results") return;
    const open = document.querySelector(
      '#title-page-metadata input[name="scan_id"]'
    );
    if (open) e.detail.parameters.open = open.value;
  });

  // --- Searching the catalogs for what was read ---

  // Elapsed seconds beside the search button, in the reading's form
  // (ingest/_ocr_results.html). The count is measured, not estimated --
  // a two-catalog search runs long enough that a spinner alone leaves
  // the user wondering whether anything is happening. The form is
  // replaced on every swap of the reading, the search's answer among
  // them, so it is looked for when a request starts. The timer stops
  // when that request ends: htmx reports the end of a request whose
  // element the answer removed from the nearest element still on the
  // page, so the request is known by its XMLHttpRequest.
  let timer = null;
  let timedRequest = null;
  document.body.addEventListener("htmx:beforeRequest", function (e) {
    const controls = document.getElementById("search-controls");
    const searchForm = controls && controls.closest("form");
    if (!searchForm || e.detail.elt !== searchForm) return;
    const out = controls.querySelector("[data-search-elapsed]");
    if (!out) return;
    const started = Date.now();
    out.textContent = " · 0s";
    clearInterval(timer);
    timedRequest = e.detail.xhr;
    timer = setInterval(function () {
      const secs = Math.round((Date.now() - started) / 1000);
      out.textContent = " · " + secs + "s";
    }, 1000);
  });
  document.body.addEventListener("htmx:afterRequest", function (e) {
    if (timedRequest === null || e.detail.xhr !== timedRequest) return;
    clearInterval(timer);
    timer = null;
    timedRequest = null;
  });
})();
