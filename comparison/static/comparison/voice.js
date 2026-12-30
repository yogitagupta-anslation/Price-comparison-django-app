/*
Voice search in the browser: record one spoken sentence and make a small WAV file of it. No library.

    import { canRecord, record, browserSpeech, canUseBrowserSpeech } from "./voice.js";

    // 1. First press of the microphone button. The browser asks for the microphone here.
    const recording = await record({
      onLevel: level => ...,       // 0 to 1, ten times a second: how loud it is now (for an animation)
      onStop: () => ...,           // the recording ended, now it is read ("Listening" -> "Reading")
    });

    // 2. It stops by itself after 1.5 s of silence, or after 12 s. A second press: recording.stop()
    //    The user left voice search: recording.cancel()

    // 3. Wait for the file (null after cancel), then send it. It is always below 600 KB.
    const wav = await recording.wav;
    if (wav) data.append("voice", wav, "voice.wav");

Everything can throw an Error, and error.message is a simple sentence that you can show.

BACKUP, only when the server is not ready (voice.is_ready() is False):
    const listening = browserSpeech({ language: "en-IN", onStop });       // also has stop() and cancel()
    const text = await listening.text;                                    // null after cancel
Attention: the browser may send the sound to its own service (Chrome: Google). Tell this to the user.
*/

const RATE = 16000;                 // samples in one second
const SILENCE_MS = 1500, MAX_MS = 12000, STEP_MS = 100;
const QUIETEST_SPEECH = 0.01;       // below this it is never speech
const NOTHING = "I heard nothing. Please try again.";

const ERRORS = {
  NotAllowedError: "The microphone is blocked. Allow it in the address bar of your browser, then try again.",
  NotFoundError: "I found no microphone on this device.",
  NotReadableError: "Another program is using your microphone. Close it, then try again.",
};


// ---------- Microphone ----------
/** Browsers give the microphone only to https pages and to localhost. */
export const canRecord = () => Boolean(window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.MediaRecorder);

async function openMicrophone() {
  if (!window.isSecureContext) throw new Error("The microphone works only on a secure page (https).");
  if (!canRecord()) throw new Error("This browser cannot record sound.");
  try {
    return await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  } catch (error) {
    throw new Error(ERRORS[error.name] ?? "The microphone does not work. Please try again.");
  }
}

/** Calls onLevel ten times a second, and onSilence once when the speaker has finished. Returns a function that ends it. */
function watchLevel(stream, onLevel, onSilence) {
  const audio = new AudioContext(), meter = audio.createAnalyser(), wave = new Float32Array(meter.fftSize);
  audio.resume();
  audio.createMediaStreamSource(stream).connect(meter);
  let room = 1, lastSpeech = 0;                    // room = the quietest level so far (a fan, a street)
  const timer = setInterval(() => {
    meter.getFloatTimeDomainData(wave);
    const level = Math.sqrt(wave.reduce((sum, value) => sum + value * value, 0) / wave.length);
    room = Math.min(room, Math.max(level, 0.001));
    if (level > Math.max(QUIETEST_SPEECH, room * 3)) lastSpeech = Date.now();
    onLevel(Math.min(level * 5, 1));               // normal speech is about 0.1
    if (lastSpeech && Date.now() - lastSpeech > SILENCE_MS) onSilence();
  }, STEP_MS);
  return () => { clearInterval(timer); audio.close(); };
}


// ---------- Record ----------
/** See the top of this file. */
export async function record({ onLevel = () => {}, onStop = () => {} } = {}) {
  const stream = await openMicrophone();
  const recorder = new MediaRecorder(stream), pieces = [];
  let cancelled = false;
  const stop = () => { if (recorder.state !== "inactive") recorder.stop(); };
  const endWatch = watchLevel(stream, onLevel, stop);
  const timer = setTimeout(stop, MAX_MS);

  const ended = new Promise(done => recorder.onstop = done);      // also when the microphone is pulled out
  recorder.ondataavailable = event => pieces.push(event.data);
  recorder.start();

  async function finish() {
    await ended;
    clearTimeout(timer);
    endWatch();
    stream.getTracks().forEach(track => track.stop());           // the red sign of the browser goes away
    if (cancelled) return null;
    onStop();
    return makeWav(new Blob(pieces, { type: recorder.mimeType }));
  }
  const wav = finish();
  wav.catch(() => {});                                            // the page gets the error when it waits for wav
  return { stop, cancel: () => { cancelled = true; stop(); }, wav };
}


// ---------- Any sound -> WAV, 16 kHz, mono, 16-bit ----------
export async function makeWav(blob) {
  try {
    const data = await blob.arrayBuffer();
    const sound = await new OfflineAudioContext(1, 1, RATE).decodeAudioData(data);      // it also changes the rate to 16 kHz
    return new Blob([wavHeader(sound.length), toMono(sound)], { type: "audio/wav" });
  } catch {
    throw new Error(NOTHING);                                     // stopped before any sound came
  }
}

/** The middle of all channels, as 16-bit numbers. */
function toMono(sound) {
  const channels = Array.from({ length: sound.numberOfChannels }, (_, index) => sound.getChannelData(index));
  return Int16Array.from({ length: sound.length }, (_, at) => {
    const value = channels.reduce((sum, channel) => sum + channel[at], 0) / channels.length;
    return Math.max(-1, Math.min(1, value)) * 32767;
  });
}

/** The 44 bytes at the start of every WAV file. */
function wavHeader(samples) {
  const view = new DataView(new ArrayBuffer(44)), size = samples * 2;
  const text = (at, letters) => [...letters].forEach((letter, index) => view.setUint8(at + index, letter.charCodeAt(0)));
  text(0, "RIFF"); view.setUint32(4, 36 + size, true); text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);                // normal sound, not compressed
  view.setUint16(22, 1, true);                // mono
  view.setUint32(24, RATE, true);
  view.setUint32(28, RATE * 2, true);         // bytes in one second
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);               // 16-bit
  text(36, "data"); view.setUint32(40, size, true);
  return view;
}


// ---------- Backup: the speech service of the browser ----------
const Speech = window.SpeechRecognition ?? window.webkitSpeechRecognition;
const SPEECH_ERRORS = {
  "not-allowed": ERRORS.NotAllowedError, "service-not-allowed": ERRORS.NotAllowedError, "audio-capture": ERRORS.NotFoundError,
  "no-speech": NOTHING, network: "The speech service of your browser is not reachable. Please type the name.",
};

export const canUseBrowserSpeech = () => Boolean(Speech);

/** See BACKUP at the top of this file: the sound may leave this computer. */
export function browserSpeech({ language = "en-IN", onStop = () => {} } = {}) {
  if (!Speech) throw new Error("This browser cannot listen. Please type the name.");
  const listener = new Speech();
  listener.lang = language;
  let heard = "", problem = "", cancelled = false;
  listener.onresult = event => heard = event.results[0][0].transcript;
  listener.onerror = event => problem = SPEECH_ERRORS[event.error] ?? "The browser could not listen. Please type the name.";
  const text = new Promise((done, fail) => listener.onend = () => {
    if (cancelled) return done(null);
    onStop();
    heard ? done(heard) : fail(new Error(problem || NOTHING));
  });
  listener.start();
  return { stop: () => listener.stop(), cancel: () => { cancelled = true; listener.abort(); }, text };
}
