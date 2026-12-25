/**
 * Reading an ISBN barcode with the camera.
 *
 * Every browser decodes with ZXing-C++, compiled to WebAssembly and
 * served from static/vendor/, so a phone reads a barcode the same way
 * whichever browser it runs and nothing comes from another site. Chrome
 * and Safari on an iPhone have no barcode reader of their own.
 *
 * The camera is asked for 1920x1080 frames. A phone's main camera does
 * not focus closer than about 15 to 20 cm, and at that distance a
 * barcode in a small frame is too few pixels across to read. Where the
 * browser offers it, the camera is asked to keep focusing. Only the part
 * of each frame inside the guide box is decoded.
 *
 * A number is taken once two reads in a row agree on it and it is an
 * ISBN-13 whose check digit is right. It goes into the ISBN field and
 * the lookup form is sent.
 *
 * The number sent last is not taken again while its barcode stays in
 * front of the camera, which starts again by itself on a phone: only
 * once another number has been read, or no barcode has been seen for a
 * second.
 */

(function () {
  "use strict";

  const video = document.getElementById("barcode-video");
  const startBtn = document.getElementById("start-scan-btn");
  const stopBtn = document.getElementById("stop-scan-btn");
  const torchBtn = document.getElementById("torch-btn");
  const statusEl = document.getElementById("scan-status");
  const isbnInput = document.getElementById("isbn-input");
  const viewfinder = document.getElementById("viewfinder");
  const wasmUrl = document.currentScript
    ? document.currentScript.dataset.zxingWasm
    : null;

  if (!video || !isbnInput) return;

  const REQUIRED_READS = 2;
  // The guide box, as a share of the picture the viewfinder shows. The
  // .scan-guide rule in assets/input.css draws the same box.
  const GUIDE = { width: 0.8, height: 0.4 };
  const READER_OPTIONS = {
    formats: ["EAN13"],
    tryHarder: true,
    maxNumberOfSymbols: 1,
  };
  const HOLD_IT_HERE =
    "Hold the barcode inside the box, about 20 cm from the camera.";
  // How long the barcode sent last has to be out of sight before it can
  // be taken again.
  const GONE_AFTER_MS = 1000;

  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d", { willReadFrequently: true });

  let scanning = false;
  // Each start and each stop, counted. A start waiting for the camera,
  // or for the browser to ask whether it may have it, goes on only if
  // nothing has stopped or started the scanning since.
  let attempt = 0;
  let stream = null;
  let animationId = null;
  let torchOn = false;
  let lastRead = null;
  let readCount = 0;
  // The number sent last, and when the camera last saw it. Kept when the
  // camera stops and starts again.
  let lastSent = null;
  let lastSentSeen = 0;

  function isISBN13(value) {
    if (!/^97[89]\d{10}$/.test(value)) return false;
    let sum = 0;
    for (let i = 0; i < 12; i++) {
      sum += Number(value[i]) * (i % 2 === 0 ? 1 : 3);
    }
    return (10 - (sum % 10)) % 10 === Number(value[12]);
  }

  function setStatus(msg, isWarning) {
    if (!statusEl) return;
    // The same words written again would be read out again.
    if (statusEl.textContent !== msg) statusEl.textContent = msg;
    statusEl.classList.toggle("text-warning", !!isWarning);
    statusEl.classList.toggle("text-muted", !isWarning);
  }

  function flashSuccess() {
    viewfinder.classList.add("scan-success");
    setTimeout(() => viewfinder.classList.remove("scan-success"), 600);
  }

  function confirmRead(value) {
    if (value === lastRead) {
      readCount++;
    } else {
      lastRead = value;
      readCount = 1;
    }
    return readCount >= REQUIRED_READS;
  }

  // What one frame read, *value*, or null for no ISBN, says of the
  // number sent last. True while that barcode is still in view. Once
  // another number is read, or none for GONE_AFTER_MS, it is forgotten
  // and can be taken again.
  function stillInView(value) {
    if (lastSent === null) return false;
    const now = performance.now();
    if (value === lastSent) {
      lastSentSeen = now;
      setStatus("ISBN " + lastSent + " has been sent. Hold up the next barcode.");
      return true;
    }
    if (value !== null || now - lastSentSeen > GONE_AFTER_MS) {
      lastSent = null;
      setStatus(HOLD_IT_HERE);
    }
    return false;
  }

  function onDetected(isbn) {
    if (!scanning) return;
    scanning = false;
    lastSent = isbn;
    isbnInput.value = isbn;
    flashSuccess();

    const form = isbnInput.closest("form");
    if (form) htmx.trigger(form, "submit");

    stopScanning();
  }

  // --- Decoding ---

  function prepareDecoder() {
    // Loads the WebAssembly the first time; afterwards it is ready.
    return ZXingWASM.prepareZXingModule({
      overrides: {
        locateFile: (path, prefix) =>
          path.endsWith(".wasm") ? wasmUrl : prefix + path,
      },
      fireImmediately: true,
    });
  }

  function guideRegion() {
    // The video fills the viewfinder with object-fit: cover, so the
    // camera's frame is cut to the viewfinder's shape and the guide box
    // is a share of what is left.
    const frameWidth = video.videoWidth;
    const frameHeight = video.videoHeight;
    const scale = Math.max(
      viewfinder.clientWidth / frameWidth,
      viewfinder.clientHeight / frameHeight
    );
    const width = Math.round((viewfinder.clientWidth / scale) * GUIDE.width);
    const height = Math.round(
      (viewfinder.clientHeight / scale) * GUIDE.height
    );
    return {
      x: Math.round((frameWidth - width) / 2),
      y: Math.round((frameHeight - height) / 2),
      width: width,
      height: height,
    };
  }

  async function readFrame() {
    if (!scanning) return;
    if (video.readyState >= 2 && video.videoWidth) {
      const box = guideRegion();
      canvas.width = box.width;
      canvas.height = box.height;
      context.drawImage(
        video,
        box.x, box.y, box.width, box.height,
        0, 0, box.width, box.height
      );
      try {
        const results = await ZXingWASM.readBarcodes(
          context.getImageData(0, 0, box.width, box.height),
          READER_OPTIONS
        );
        const read = results.find(
          (result) => result.isValid && isISBN13(result.text)
        );
        const value = read ? read.text : null;
        if (!stillInView(value) && value !== null && confirmRead(value)) {
          onDetected(value);
          return;
        }
      } catch (_) {
        // A frame the decoder could not take; the next one will do.
      }
    }
    if (scanning) animationId = requestAnimationFrame(readFrame);
  }

  // --- Camera ---

  // Opens the camera for the start counted *thisAttempt*. A camera
  // handed over after that start was stopped is turned off again.
  async function startCamera(thisAttempt) {
    try {
      const opened = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
      });
      if (thisAttempt !== attempt) {
        opened.getTracks().forEach((t) => t.stop());
        return false;
      }
      stream = opened;
      video.srcObject = stream;
      await video.play();
      return thisAttempt === attempt;
    } catch (e) {
      // Stopping while the video starts to play interrupts it.
      if (thisAttempt !== attempt) return false;
      if (e.name === "NotAllowedError") {
        setStatus(
          "Camera access was denied. To enable it: open your browser settings, " +
            "find this site, and allow camera access. Then tap \"Scan with the camera\" again.",
          true,
        );
      } else if (e.name === "NotFoundError") {
        setStatus("No camera was found on this device. Type the ISBN instead.", true);
      } else {
        setStatus("Camera error: " + e.message + ". Type the ISBN instead.", true);
      }
      stopScanning({ keepStatus: true });
      return false;
    }
  }

  function keepFocusing() {
    const track = stream.getVideoTracks()[0];
    const caps = track.getCapabilities ? track.getCapabilities() : {};
    if (Array.isArray(caps.focusMode) && caps.focusMode.includes("continuous")) {
      track
        .applyConstraints({ advanced: [{ focusMode: "continuous" }] })
        .catch(() => {});
    }
  }

  function supportsTorch() {
    if (!stream) return false;
    const track = stream.getVideoTracks()[0];
    const caps = track.getCapabilities ? track.getCapabilities() : {};
    return caps.torch === true || (Array.isArray(caps.torch) && caps.torch.includes(true));
  }

  async function toggleTorch() {
    if (!stream) return;
    torchOn = !torchOn;
    const track = stream.getVideoTracks()[0];
    try {
      await track.applyConstraints({ advanced: [{ torch: torchOn }] });
      torchBtn.setAttribute("aria-pressed", torchOn);
    } catch (_) {
      // Torch not supported on this track.
    }
  }

  // --- Start / stop ---

  async function startScanning() {
    const thisAttempt = ++attempt;
    scanning = true;
    lastRead = null;
    readCount = 0;
    viewfinder.classList.remove("hidden");
    startBtn.classList.add("hidden");
    stopBtn.classList.remove("hidden");
    setStatus("Starting the camera…");

    if (typeof ZXingWASM === "undefined" || !wasmUrl) {
      setStatus("The barcode reader did not load. Type the ISBN instead.", true);
      stopScanning({ keepStatus: true });
      return;
    }
    const decoder = prepareDecoder().then(
      () => true,
      () => false
    );
    if (!(await startCamera(thisAttempt))) return;
    const decoderReady = await decoder;
    if (thisAttempt !== attempt) return;
    if (!decoderReady) {
      setStatus("The barcode reader did not load. Type the ISBN instead.", true);
      stopScanning({ keepStatus: true });
      return;
    }

    keepFocusing();
    if (supportsTorch()) torchBtn.classList.remove("hidden");
    setStatus(HOLD_IT_HERE);
    // The time out of sight is counted while the camera is looking.
    lastSentSeen = performance.now();
    animationId = requestAnimationFrame(readFrame);
  }

  function stopScanning(options) {
    scanning = false;
    attempt++;
    if (animationId) {
      cancelAnimationFrame(animationId);
      animationId = null;
    }
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
      stream = null;
    }
    video.srcObject = null;
    torchOn = false;
    viewfinder.classList.add("hidden");
    startBtn.classList.remove("hidden");
    stopBtn.classList.add("hidden");
    torchBtn.classList.add("hidden");
    if (!(options && options.keepStatus)) setStatus("");
  }

  startBtn.addEventListener("click", startScanning);
  stopBtn.addEventListener("click", () => stopScanning());
  torchBtn.addEventListener("click", toggleTorch);
})();
