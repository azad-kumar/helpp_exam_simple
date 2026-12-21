const express = require('express');
const multer = require('multer');
const path = require('path');
const fs = require('fs');

const app = express();
const PORT = process.env.PORT || 3000;

// Parse JSON request bodies
app.use(express.json());

const UPLOAD_DIR = path.join(__dirname, 'uploads');
// Serve the frontend from the repo root (index.html lives here)
const PUBLIC_DIR = __dirname;

// Ensure uploads directory exists
if (!fs.existsSync(UPLOAD_DIR)) {
  fs.mkdirSync(UPLOAD_DIR, { recursive: true });
}

// Sanitize an uploaded filename so it cannot inject unwanted characters (e.g. HTML)
// into the derived URL. Keeps letters, digits, dots, dashes and underscores only.
function safeFilename(name) {
  return name.replace(/[^\w.\-]/g, '_');
}

// Multer storage config
const storage = multer.diskStorage({
  destination: (req, file, cb) => cb(null, UPLOAD_DIR),
  filename: (req, file, cb) => cb(null, Date.now() + '-' + safeFilename(file.originalname))
});
const upload = multer({ storage });

// In-memory list of uploaded image filenames (most recent last)
const uploadedImages = [];

// Refresh from disk at startup (in case files already exist)
fs.readdirSync(UPLOAD_DIR).forEach((name) => uploadedImages.push(name));

// The answer value (a number or list, updated/replaced on each submit)
let answer = null;
// The free-text answer (replaced on each submit that includes one)
let answerText = null;
// Max length for the free-text answer
const MAX_ANSWER_TEXT = 1000;
const MAX_OPTION_VALUE = 6;
// Multiple-answers mode: when on, every submitted answer is also kept in a list
let multipleAnswersMode = false;
const submittedAnswers = [];

// POST /upload — accept an image upload (a new question)
app.post('/upload', upload.single('image'), (req, res) => {
  if (!req.file) {
    return res.status(400).json({ error: 'No image file uploaded (field name must be "image")' });
  }
  uploadedImages.push(req.file.filename);
  // Reset the answer when a new image is uploaded so it doesn't carry over
  answer = 0;
  answerText = null;
  submittedAnswers.length = 0;
  res.json({
    message: 'Image uploaded successfully',
    filename: req.file.filename,
    url: '/uploads/' + req.file.filename
  });
});

// GET /clear-images — delete all posted images and reset the answer
app.get('/clear-images', (req, res) => {
  // Delete the files from disk
  try {
    fs.readdirSync(UPLOAD_DIR).forEach((name) => {
      fs.unlinkSync(path.join(UPLOAD_DIR, name));
    });
  } catch (e) {
    // ignore
  }
  uploadedImages.length = 0;
  answer = null;
  answerText = null;
  submittedAnswers.length = 0;
  res.json({
    message: 'All images cleared',
    uploadedImages: uploadedImages.length,
    answer
  });
});

// GET /image — return the most recently uploaded image URL (if any)
app.get('/image', (req, res) => {
  if (uploadedImages.length === 0) {
    return res.json({ url: null });
  }
  const latest = uploadedImages[uploadedImages.length - 1];
  res.json({ url: '/uploads/' + latest });
});

// GET /images — return every uploaded image in queue order (oldest first)
app.get('/images', (req, res) => {
  res.json({
    images: uploadedImages.map((name) => ({ filename: name, url: '/uploads/' + name }))
  });
});

// GET /advance — remove the current (front/oldest) image and its file,
// so the next queued image moves into the active slot
app.get('/advance', (req, res) => {
  if (uploadedImages.length === 0) {
    return res.json({ message: 'No images to advance', images: [] });
  }
  const removed = uploadedImages.shift();
  try {
    fs.unlinkSync(path.join(UPLOAD_DIR, removed));
  } catch (e) {
    // ignore — the in-memory queue is the source of truth for the UI
  }
  res.json({
    message: 'Advanced to next image',
    removed,
    images: uploadedImages.map((name) => ({ filename: name, url: '/uploads/' + name }))
  });
});

// GET /advance-all — finish the current answer and remove every pending image.
// The submitted answer is kept; only the image queue is cleared.
app.get('/advance-all', (req, res) => {
  const removed = uploadedImages.splice(0);
  removed.forEach((name) => {
    try {
      fs.unlinkSync(path.join(UPLOAD_DIR, name));
    } catch (e) {
      // ignore — the in-memory queue is the source of truth for the UI
    }
  });
  res.json({
    message: 'All pending images completed',
    removed,
    images: []
  });
});

// Validate an option value: a single integer 1-6, or a non-empty list of them
function isValidOptionValue(value) {
  if (Array.isArray(value)) {
    return value.length > 0 &&
      value.every((v) => typeof v === 'number' && Number.isInteger(v) && v >= 1 && v <= MAX_OPTION_VALUE);
  }
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= MAX_OPTION_VALUE;
}

// Validate a free-text answer: a string (may be empty only if omitted), max length enforced
function isValidAnswerText(text) {
  return typeof text === 'string' && text.length <= MAX_ANSWER_TEXT;
}

// POST /answer — update the answer value and/or free-text answer.
// Body: { value?, text? } where value is a single option or a list (multiple mode)
// and text is the free-text answer. At least one of the two is required.
app.post('/answer', (req, res) => {
  const body = req.body || {};
  const hasValue = body.value !== undefined && body.value !== null;
  const hasText = typeof body.text === 'string' && body.text.trim().length > 0;

  if (!hasValue && !hasText) {
    return res.status(400).json({ error: 'Either an answer value or answer text is required' });
  }
  if (hasValue && !isValidOptionValue(body.value)) {
    return res.status(400).json({ error: 'answer value must be a number 1-6 (or a non-empty list of them)' });
  }
  if (hasText && !isValidAnswerText(body.text)) {
    return res.status(400).json({ error: 'answer text must be a string of at most ' + MAX_ANSWER_TEXT + ' characters' });
  }

  if (hasValue) answer = body.value;
  if (hasText) answerText = body.text.trim();
  // In multiple mode, keep every submitted answer (value and/or text)
  if (multipleAnswersMode) {
    submittedAnswers.push({ value: hasValue ? body.value : null, text: hasText ? body.text.trim() : null });
  }
  res.json({ message: 'Answer updated', answer, text: answerText, submittedAnswers });
});

// GET /answer — return the stored answer value and free-text answer
app.get('/answer', (req, res) => {
  res.json({ answer, text: answerText });
});

// POST /set-answer-mode — switch between single/multiple answer modes
// Body: { mode: "single" | "multiple" }. Only resets the answer history when
// turning multiple mode back on, so a live multiple-mode session keeps its values.
app.post('/set-answer-mode', (req, res) => {
  const { mode } = req.body || {};
  const enabling = mode === 'multiple';
  if (mode !== 'single' && mode !== 'multiple') {
    return res.status(400).json({ error: 'mode must be "single" or "multiple"' });
  }
  if (enabling) {
    submittedAnswers.length = 0;
  }
  multipleAnswersMode = enabling;
  res.json({ message: mode + ' answer mode', mode, submittedAnswers });
});

// GET /answers — return the list of answers submitted while in multiple mode
app.get('/answers', (req, res) => {
  res.json({ multipleAnswersMode, submittedAnswers });
});

// Serve uploaded images and the static frontend
app.use('/uploads', express.static(UPLOAD_DIR));
app.use(express.static(PUBLIC_DIR));

// Only start listening when run directly (not when imported by tests)
if (require.main === module) {
  app.listen(PORT, () => {
    console.log(`Server running at http://localhost:${PORT}`);
  });
}

module.exports = app;
