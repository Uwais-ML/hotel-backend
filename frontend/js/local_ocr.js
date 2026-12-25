// Client-side Aadhaar OCR using Tesseract.js (runs locally in the user's browser).
// No Aadhaar card image is uploaded to the server.

const TESSERACT_CDN = "https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js";

let loadPromise = null;

function loadTesseract() {
  if (window.Tesseract) return Promise.resolve(window.Tesseract);
  if (loadPromise) return loadPromise;
  loadPromise = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = TESSERACT_CDN;
    script.async = true;
    script.onload = () => {
      if (window.Tesseract) resolve(window.Tesseract);
      else reject(new Error("OCR library did not initialize."));
    };
    script.onerror = () => {
      loadPromise = null;
      reject(new Error("Could not load local OCR engine."));
    };
    document.head.appendChild(script);
  });
  return loadPromise;
}

const NOISE_WORDS = [
  "government",
  "india",
  "uidai",
  "unique",
  "identification",
  "authority",
  "aadhaar",
  "enrolment",
  "enrollment",
  "dob",
  "birth",
  "year",
  "male",
  "female",
  "transgender",
  "address",
  "help",
  "www",
  "http",
];

function extractAadhaarNumber(text) {
  const spaced = text.match(/\b(\d{4}[\s-]\d{4}[\s-]\d{4})\b/);
  if (spaced) return spaced[1].replace(/\D/g, "");
  const plain = text.match(/\b(\d{12})\b/);
  if (plain) return plain[1];
  return null;
}

function extractName(text) {
  const lines = text
    .split(/\r?\n/)
    .map((l) => l.replace(/[^A-Za-z.\s]/g, " ").replace(/\s+/g, " ").trim())
    .filter((l) => l.length >= 3 && l.length <= 60);

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const lower = line.toLowerCase();
    if (NOISE_WORDS.some((w) => lower.includes(w))) continue;
    const words = line.split(" ").filter((w) => w.length >= 2);
    if (words.length >= 1 && words.length <= 4) {
      return line
        .split(" ")
        .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
        .join(" ");
    }
  }
  return null;
}

export async function extractAadhaarLocally(file, onProgress) {
  if (onProgress) onProgress("Loading local OCR engine (first time only)...");
  const Tesseract = await loadTesseract();

  const result = await Tesseract.recognize(file, "eng", {
    logger: (msg) => {
      if (!onProgress) return;
      if (msg.status === "recognizing text" && typeof msg.progress === "number") {
        onProgress("Scanning on your device: " + Math.round(msg.progress * 100) + "%");
      }
    },
  });

  const text = (result && result.data && result.data.text) || "";
  const aadhaar_number = extractAadhaarNumber(text);
  const name = extractName(text);
  const extracted = Boolean(aadhaar_number || name);

  return {
    extracted,
    name,
    aadhaar_number,
    message: extracted
      ? "Read locally on your device (image was not sent to the server). Please double-check the fields."
      : "Could not read this card clearly on your device. Please type the details manually.",
  };
}
