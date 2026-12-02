"use strict";
const $ = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="app-token"]').content;
let working = false, controller = null, recorder = null, recordingStream = null, recordTimer = null;
let completedOutput = false, recordingLanguage = null, speechInstalled = false;
let lastTarget = "en";

function message(text = "") { $("message").textContent = text; $("message").hidden = !text; }
function count() { $("count").textContent = `${$("input").value.length.toLocaleString()} / 20,000`; }
function clearResult() {
  $("output").value = ""; completedOutput = false;
  $("copy").disabled = $("download").disabled = true;
  $("warnings").hidden = true; $("output-label").textContent = "A new way to say it.";
}
function setWorking(value, cancellable = false) {
  working = value;
  for (const id of ["translate", "source", "target", "swap", "clear", "example", "document-file", "audio-file"]) $(id).disabled = value;
  $("input").readOnly = value;
  $("record").disabled = value || !speechInstalled;
  $("cancel").hidden = !value || !cancellable;
  document.querySelectorAll(".tab").forEach((tab) => { tab.disabled = value; });
  $("translate").textContent = value ? "Working…" : "Translate text";
}
function activateTab(mode) {
  document.querySelectorAll(".tab").forEach((tab) => {
    const selected = tab.dataset.mode === mode;
    tab.classList.toggle("active", selected); tab.setAttribute("aria-selected", selected); tab.tabIndex = selected ? 0 : -1;
    $(`panel-${tab.dataset.mode}`).hidden = !selected;
  });
}
document.querySelectorAll(".tab").forEach((tab, index, tabs) => {
  tab.addEventListener("click", () => activateTab(tab.dataset.mode));
  tab.addEventListener("keydown", (event) => {
    let next;
    if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
    if (event.key === "ArrowLeft") next = (index + tabs.length - 1) % tabs.length;
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = tabs.length - 1;
    if (next !== undefined) { event.preventDefault(); activateTab(tabs[next].dataset.mode); tabs[next].focus(); }
  });
});
$("input").addEventListener("input", () => { count(); clearResult(); });
$("clear").addEventListener("click", () => { $("input").value = ""; count(); clearResult(); message(); $("progress").textContent = "Ready when you are."; });
$("example").addEventListener("click", () => {
  const examples = { ms: "Selamat pagi! Saya ingin belajar bahasa baharu. Bolehkah anda membantu saya?",
    ml: "നമസ്കാരം! എനിക്ക് ഒരു പുതിയ ഭാഷ പഠിക്കണം. എന്നെ സഹായിക്കാമോ?",
    en: "Good morning! I would like to learn a new language. Can you help me?" };
  $("input").value = examples[$("source").value]; count(); clearResult(); message();
});
for (const id of ["source", "target"]) $(id).addEventListener("change", () => {
  if ($("source").value === $("target").value) $(id === "source" ? "target" : "source").value = ["en", "ms", "ml"].find((language) => language !== $(id).value);
  clearResult();
});
$("swap").addEventListener("click", () => {
  const source = $("source").value; $("source").value = $("target").value; $("target").value = source;
  if (completedOutput) $("input").value = $("output").value;
  count(); clearResult();
});

async function request(path, options) {
  const response = await fetch(path, { ...options, headers: { "X-App-Token": token, ...options.headers } });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : `Request failed (${response.status}). Check your input and try again.`);
  }
  return response;
}

$("translate").addEventListener("click", async () => {
  if (working) return;
  if (!$("input").value.trim()) { message("Enter text, upload a document, or record your voice first."); $("input").focus(); return; }
  message(); clearResult(); controller = new AbortController(); setWorking(true, true);
  $("progress").textContent = "Starting translation…";
  lastTarget = $("target").value;
  try {
    const response = await request("/api/translate", { method: "POST", signal: controller.signal,
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: $("input").value, source: $("source").value, target: lastTarget }) });
    const reader = response.body.getReader(), decoder = new TextDecoder(); let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      let newline;
      while ((newline = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, newline); buffer = buffer.slice(newline + 1);
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (event.type === "error") throw new Error(event.message);
        if (event.type === "start") $("progress").textContent = `Translating ${event.total} passage${event.total === 1 ? "" : "s"} on your server…`;
        if (event.type === "chunk") {
          $("output").value += event.text;
          $("progress").textContent = `Translated ${event.completed} of ${event.total} passages…`;
        }
        if (event.type === "done") {
          completedOutput = true;
          $("warnings").textContent = event.warnings.join(" "); $("warnings").hidden = !event.warnings.length;
        }
      }
      if (done) break;
    }
    if (!completedOutput) throw new Error("The connection ended before translation finished. Please try again.");
    $("output-label").textContent = "Translation complete";
    $("progress").textContent = "Done. Take a moment to review your translation.";
    $("copy").disabled = $("download").disabled = false;
  } catch (error) {
    clearResult();
    if (error.name !== "AbortError") message(error.message || "Could not connect to your server.");
    $("progress").textContent = error.name === "AbortError" ? "Translation cancelled." : "Translation did not complete.";
    controller?.abort();
  } finally { setWorking(false); controller = null; refreshStatus(); }
});
$("cancel").addEventListener("click", () => controller?.abort());

async function upload(file, kind, language = $("source").value) {
  if (!file || working) return;
  if (file.size > 12 * 1024 * 1024) { message("Please choose a file smaller than 12 MB."); return; }
  if (!file.size) { message("This file is empty."); return; }
  message(); clearResult(); setWorking(true);
  $("progress").textContent = kind === "document" ? "Extracting text from your document…" : "Transcribing on your server. This may take several minutes…";
  try {
    const path = kind === "document" ? `/api/extract?filename=${encodeURIComponent(file.name)}` : `/api/transcribe?source=${encodeURIComponent(language)}`;
    const response = await request(path, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file });
    const data = await response.json();
    $("input").value = data.text; count(); $("progress").textContent = data.note;
    $("input").focus();
  } catch (error) { message(error.message); $("progress").textContent = "Your file could not be processed."; }
  finally { setWorking(false); refreshStatus(); }
}
$("document-file").addEventListener("change", async (event) => { await upload(event.target.files[0], "document"); event.target.value = ""; });
$("audio-file").addEventListener("change", async (event) => { await upload(event.target.files[0], "audio"); event.target.value = ""; });

function stopRecording() {
  if (recorder?.state === "recording") recorder.stop();
  recordingStream?.getTracks().forEach((track) => track.stop());
  clearInterval(recordTimer);
}
$("record").addEventListener("click", async () => {
  if (recorder?.state === "recording") { stopRecording(); return; }
  if (working) return;
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) { message("Recording is unavailable in this browser. Open http://localhost:8000 through your SSH tunnel, or upload an audio file."); return; }
  message();
  try {
    setWorking(true);
    recordingStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    recordingLanguage = $("source").value;
    const mimeType = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find((type) => MediaRecorder.isTypeSupported(type));
    recorder = new MediaRecorder(recordingStream, mimeType ? { mimeType } : undefined);
    const pieces = []; let recordingFailed = false;
    recorder.ondataavailable = (event) => { if (event.data.size) pieces.push(event.data); };
    recorder.onerror = () => { recordingFailed = true; stopRecording(); message("Recording failed. Try uploading an audio file."); };
    recorder.onstop = async () => {
      clearInterval(recordTimer); recordingStream?.getTracks().forEach((track) => track.stop());
      $("record").classList.remove("recording"); $("record").textContent = "Record voice"; setWorking(false);
      const file = new File(pieces, "recording", { type: recorder.mimeType }); recorder = null;
      if (!recordingFailed) await upload(file, "audio", recordingLanguage);
    };
    recorder.start();
    $("record").disabled = false; $("record").classList.add("recording"); $("record").textContent = "Stop recording";
    const started = Date.now();
    $("progress").textContent = "Recording… 0 seconds";
    recordTimer = setInterval(() => {
      const seconds = Math.floor((Date.now() - started) / 1000);
      $("progress").textContent = `Recording… ${seconds} seconds`;
      if (seconds >= 59) stopRecording();
    }, 250);
  } catch (error) {
    stopRecording(); setWorking(false);
    message(error.name === "NotAllowedError" ? "Microphone access was denied. Allow it in your browser or upload an audio file." : "Could not start recording. Check your microphone or upload an audio file.");
  }
});
window.addEventListener("pagehide", stopRecording);
$("copy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("output").value); $("progress").textContent = "Translation copied."; }
  catch { $("output").select(); message("Copy is unavailable here. The translation is selected; press Ctrl+C or Cmd+C."); }
});
$("download").addEventListener("click", () => {
  const url = URL.createObjectURL(new Blob([$("output").value], { type: "text/plain;charset=utf-8" }));
  const link = document.createElement("a"); link.href = url; link.download = `translation-${lastTarget}.txt`; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
async function refreshStatus() {
  try {
    const response = await fetch("/api/status");
    if (!response.ok) throw new Error("Unavailable");
    const data = await response.json(); speechInstalled = data.speech_ready;
    $("engine-status").textContent = data.model_ready ? (data.busy ? "Engine busy" : "Local engine ready") : "Translation engine offline";
    $("engine-status").classList.toggle("ready", data.model_ready);
    $("speech-note").textContent = data.speech_ready ? "Local speech recognition. Review the transcript before translating." : "Speech setup is missing. Run the Ubuntu setup script to enable recording and transcription.";
    if (!working) $("record").disabled = !speechInstalled;
  } catch { $("engine-status").textContent = "Server connection lost"; $("engine-status").classList.remove("ready"); }
}
refreshStatus(); setInterval(refreshStatus, 15000);
