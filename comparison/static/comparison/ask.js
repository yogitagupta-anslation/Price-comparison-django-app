/*
What do you want to search? This file handles the four ways: link, text, image and voice.
    text and voice   the server first understands the sentence (budget, country, "A vs B" ...). This uses no API.
    image            the server recognises the photo, and you choose the right product
Then page.js runs the normal search.
*/
import { isBusy, lock, search, searchVersus, showHint, showProblem } from "./page.js";
import { browserSpeech, canRecord, record } from "./voice.js";

const find = selector => document.querySelector(selector);
const form = find("form[method]"), product = find("#id_product"), country = find("#id_country"), level = find("#id_level"), choice = find("#id_choice");
const usesServer = form.dataset.voice === "yes" && canRecord();         // else the browser listens, and that is less private
const HINTS = {
  link: "Paste the link of a product page. Short links work too.",
  voice: usesServer ? "Press Speak and say a product. You can correct the words before you compare. Your voice stays on this server."
    : "Press Speak and say a product. Your browser may send your voice to its own speech service.",
};
const IMAGE_HINTS = {
  low: "Low reads the barcode and the text on the box. Your photo stays on this server.",
  medium: "Medium also asks Wikipedia about the text on your photo. Your photo stays on this server.",
  high: "High also searches similar pictures and sends your photo to Google Gemini, which may use it to improve its products.",
  ultra: "Your photo is sent to Google Gemini, which may use it to improve its products, and to Google Lens through SerpApi, which keeps it for 30 days. Ultra uses API credits, up to 3 minutes.",
};
const hint = () => method() === "image" ? IMAGE_HINTS[level.value] : HINTS[method()];
const PLACEHOLDERS = {
  link: "https://www.amazon.in/dp/...", text: "Product name, or best phone under 20000", voice: "Your words appear here",
};
const isPhone = matchMedia("(max-width: 640px)");               // phones have no "Voice" above, only the microphone in the box
const isLink = text => /^(https?:\/\/\S+|[\w-]+(\.[\w-]+)+\/\S+)$/i.test(text.trim());


// ---------- Link, text, image or voice ----------
const method = () => form.elements.method.value;
let photo = null, recording = null;       // recording = while we listen

function showMethod() {
  const now = method(), isImage = now === "image";
  product.hidden = isImage;
  product.required = !isImage;                   // else the browser stops an empty hidden box
  find("#drop").hidden = !isImage;
  find("#mic").hidden = isImage;                 // on a computer you see it only in "Voice" (search.css)
  product.placeholder = PLACEHOLDERS[now] ?? "";
  if (now !== "voice") recording?.cancel?.();
  closeAnswers();
  showHint(hint());
}

function setMethod(value) {
  form.elements.method.value = value;
  showMethod();
}

form.querySelector(".methods").addEventListener("change", () => {
  showMethod();
  if (method() === "link" || method() === "text") product.focus();
});
product.addEventListener("input", () => {
  if (method() === "text" && isLink(product.value)) setMethod("link");
  else if (method() === "link" && product.value && !isLink(product.value) && product.value.includes(" ")) setMethod("text");
});
for (const box of [level, country]) box.addEventListener("change", () => showHint(box === country || method() === "image" ? hint() : undefined));


// The tooltips of the lists: "Level: High"
for (const box of form.querySelectorAll(".choice")) for (const name of ["pointerenter", "focusin", "change"]) box.addEventListener(name, () => {
  const list = box.querySelector("select"), option = list.selectedOptions[0];
  box.dataset.tip = `${list.ariaLabel}: ${(option.querySelector("span:not(.flag)")?.firstChild ?? option).textContent.trim()}`;
});


// ---------- Ask the server ----------
/** Send a form. onUpload(0 to 1) tells how much is sent: fetch() cannot do that. Returns the answer, or null */
const send = (address, body, onUpload) => new Promise(done => {
  const request = new XMLHttpRequest();
  request.open("POST", address);
  request.responseType = "json";
  if (onUpload) request.upload.onprogress = event => onUpload(event.loaded / event.total);
  request.onloadend = () => done(request.status === 200 ? request.response : null);
  request.send(body);
});

/** Returns the answer, or null after it showed the problem. words = what you read while you wait. */
async function ask(address, fields, words, onUpload) {
  const body = new FormData();
  body.set("csrfmiddlewaretoken", form.elements.csrfmiddlewaretoken.value);
  for (const [name, value] of Object.entries({ country: country.value, level: level.value, ...fields })) body.set(name, value);
  lock(true);
  showHint(words);
  const answer = await send(address, body, onUpload);
  lock(false);
  showHint(hint());
  if (!answer || answer.problem) showProblem(answer?.problem ?? "The server did not answer. Please try again.");
  return answer?.problem ? null : answer;
}

function closeAnswers() {
  find("#pick").hidden = true;
  find("#chips").hidden = true;
  find("#errors").textContent = "";
}

/** The budget travels in two hidden fields. */
function setBudget(wish) {
  form.elements.min_price.value = wish?.min_price ?? "";
  form.elements.max_price.value = wish?.max_price ?? "";
}


// ---------- Text and voice: understand the sentence ----------
const before = new Map();                        // your own location and choice, while the text uses others for one search
for (const box of [country, choice]) box.addEventListener("change", () => before.delete(box));

function takeBack() {
  for (const [box, value] of before) box.value = value;
  before.clear();
  showHint(hint());
}

function useWish(wish) {
  for (const [box, value] of [[country, wish.country], [choice, wish.choice]]) if (value) {
    before.set(box, box.value);
    box.value = value;
  }
  setBudget(wish);
  showHint();
}

/** What we understood, and a way out if it is wrong. */
function showChips(wish, text) {
  const box = find("#chips");
  while (box.children.length > 1) box.lastChild.remove();
  for (const chip of wish.chips) box.append(Object.assign(document.createElement("span"), { className: "pill accent", textContent: chip.text, title: chip.name }));
  const exact = Object.assign(document.createElement("button"), { type: "button", textContent: "Search my exact words instead" });
  exact.addEventListener("click", () => {
    if (isBusy()) return;
    closeAnswers();
    takeBack();
    setBudget(null);
    search(text);
  });
  box.append(exact);
  for (const note of wish.notes) box.append(Object.assign(document.createElement("small"), { textContent: note }));
  box.hidden = wish.product === text || (!wish.chips.length && !wish.notes.length);         // a plain name: nothing to explain
}

async function searchText(text) {
  if (isLink(text)) return search(text);
  const wish = await ask("understand/", { product: text }, "Reading your words...");
  if (!wish) return;
  if (wish.question) {
    showChips(wish, text);
    return showProblem(wish.question);
  }
  useWish(wish);
  showChips(wish, text);
  if (wish.intent === "discover") return suggest(text);
  if (wish.intent === "compare") return searchVersus(wish.compare);
  return search(wish.product);
}

/** "best phone under 20000": show products to choose from. */
async function suggest(text, category = "") {
  const answer = await ask("suggest/", { product: text, category }, "Looking for products that fit...");
  if (!answer) return;
  if (answer.ideas.length) {
    showCards("What kind of gift?", "Choose one, then you get products inside your budget.", answer.ideas.map(title => ({ title })), idea => suggest(text, idea.title));
  } else {
    showCards("Choose a product", "Then we compare its price in all shops. The order comes from the ratings of buyers.", answer.cards, card => search(card.title.split(" | ")[0]));             // "iQOO Z10 (Blue, 128GB) | 6000mAh ..."
  }
}


// ---------- Products to choose from ----------
function makeCard(card, choose) {
  const button = Object.assign(document.createElement("button"), { type: "button" });
  const add = (tag, text, name = "") => text && button.append(Object.assign(document.createElement(tag), { textContent: text, className: name }));
  if (card.image?.startsWith("https://")) button.append(Object.assign(document.createElement("img"), { src: card.image, alt: "", loading: "lazy", referrerPolicy: "no-referrer" }));
  add("b", card.title);
  add("span", card.price_text, "cheap");
  add("small", card.rating ? `${card.rating} out of 5${card.rating_count ? ` from ${card.rating_count.toLocaleString("en-IN")} ratings` : ""}` : "");
  add("small", card.reason);
  button.addEventListener("click", () => {
    if (isBusy()) return;
    find("#pick").hidden = true;
    choose(card);
  });
  const item = document.createElement("li");
  item.append(button);
  return item;
}

function showCards(title, note, cards, choose) {
  const box = find("#pick");
  box.querySelector("h2").textContent = title;
  find("#pick-note").textContent = note;
  box.querySelector("ul").replaceChildren(...cards.map(card => makeCard(card, choose)));
  find("#own-name").hidden = method() !== "image";
  box.hidden = false;
  find("#result").hidden = find("#versus").hidden = true;                    // the results of the search before
  box.querySelector("h2").focus();
}


// ---------- Image ----------
/** What is wrong with this file? "" = nothing */
function photoProblem(file) {
  if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) return "Wrong format. Use a JPEG, PNG or WebP photo.";
  return file.size > 8_000_000 ? "Too large. The limit is 8 MB." : "";
}

function setPhoto(file) {
  if (isBusy()) return;
  if (method() !== "image") setMethod("image");
  closeAnswers();
  find("#file").hidden = !file;
  URL.revokeObjectURL(find("#preview").src);
  const problem = file && photoProblem(file);
  photo = problem ? null : file;
  if (!file) return;
  if (document.activeElement === find("#photo") || document.activeElement === document.body) find("#change-photo").focus({ preventScroll: true });     // the upload box is gone now
  find("#photo-name").textContent = file.name;
  find("#photo-size").textContent = file.size < 1e6 ? `${Math.ceil(file.size / 1000)} KB` : `${(file.size / 1e6).toFixed(1)} MB`;
  if (photo) find("#preview").src = URL.createObjectURL(file);
  find("#file").classList.toggle("has-picture", !problem);
  showPhotoState(problem || "Ready to search", problem ? "wrong" : "good");
}

/** The words in the photo card. state = good (green), busy (spinner and bar) or wrong (red). sent = how much of the photo is uploaded, 0 to 1 */
function showPhotoState(words, state, sent = 1) {
  find("#photo-state").textContent = words;
  find("#file").dataset.state = state;
  find("#file").style.setProperty("--sent", sent);
}

find("#preview").addEventListener("error", () => {
  if (!photo) return;
  photo = null;
  find("#file").classList.remove("has-picture");
  showPhotoState("This photo cannot be opened. Choose another one.", "wrong");
});

find("#photo").addEventListener("change", event => {
  if (event.target.files[0]) setPhoto(event.target.files[0]);
  event.target.value = "";                       // so you can choose the same photo again
});
find("#change-photo").addEventListener("click", () => find("#photo").click());
find("#remove-photo").addEventListener("click", () => {
  setPhoto(null);
  find("#photo").focus();
});
document.addEventListener("paste", event => {
  const file = [...event.clipboardData.files].find(file => file.type.startsWith("image/"));
  if (!file || event.clipboardData.getData("text/plain")) return;             // Excel copies the text and a picture of it
  event.preventDefault();
  setPhoto(file);
});
for (const name of ["dragover", "dragleave", "drop"]) document.addEventListener(name, event => {
  if (![...event.dataTransfer?.types ?? []].includes("Files")) return;
  event.preventDefault();                        // without this the browser opens the photo
  find(".bar").classList.toggle("is-over", name === "dragover");
  if (name !== "drop" || isBusy()) return;
  if (event.dataTransfer.files.length > 1) showProblem("Only one photo is allowed. Please drop one photo.");
  else if (event.dataTransfer.files[0]) setPhoto(event.dataTransfer.files[0]);
});

async function searchPhoto() {
  if (!photo) return showProblem("Choose a photo first.");
  const showUpload = sent => showPhotoState(sent < 1 ? `Uploading ${Math.floor(sent * 100)}%` : "Uploaded. Looking at your photo...", "busy", sent);
  showUpload(0);
  const answer = await ask("recognise/", { photo }, "Looking at your photo...", showUpload);
  showPhotoState(answer ? "Recognised" : "Not recognised. Try again or choose another photo.", answer ? "good" : "wrong");
  if (!answer) return;
  setBudget(null);
  const input = find("#own-name input");
  input.value = answer.candidates[0]?.title ?? "";
  showCards("Which product is it?", "A photo cannot show the storage or size. Press the right product, or correct the name below and add them.", answer.candidates, card => {
    input.value = card.title;
    search(card.title);
  });
}

find("#own-name").addEventListener("submit", event => {
  event.preventDefault();
  const name = find("#own-name input").value.trim();
  if (!name || isBusy()) return;
  find("#pick").hidden = true;
  search(name);
});


// ---------- Voice ----------
function showMic(isOn) {
  find("#mic").setAttribute("aria-pressed", isOn);
  find("#mic span").textContent = find("#mic").dataset.tip = isOn ? "Stop" : "Speak";
}

/** Returns the spoken words, or nothing if you left voice search. */
async function readVoice() {
  const onStop = () => showMic(false);
  if (!usesServer) {
    recording = browserSpeech({ language: { US: "en-US", GB: "en-GB" }[country.value] ?? "en-IN", onStop });
    return recording.text;
  }
  recording = await record({ onStop, onLevel: size => find("#mic").style.setProperty("--level", size) });
  if (method() !== "voice") recording.cancel();            // you left while the browser asked for the microphone
  const sound = await recording.wav;
  return sound && (await ask("hear/", { sound }, "Writing down your words..."))?.text;
}

async function listen() {
  if (recording) return recording.stop?.();
  if (isBusy()) return;
  if (method() !== "voice") setMethod("voice");
  closeAnswers();
  recording = {};                                // the browser asks for the microphone now
  showMic(true);
  showHint(`Listening${usesServer ? ", in any language" : ""}... It stops by itself when you are silent. ${usesServer ? "Your voice stays on this server." : "Your browser may use its own speech service."}`);
  const text = await readVoice().catch(error => showProblem(error.message));
  recording = null;
  showMic(false);
  if (method() !== "voice") return;
  if (isPhone.matches) {
    form.elements.method.value = "text";
    product.placeholder = PLACEHOLDERS.text;
  }
  showHint(hint());
  if (!text) return;
  product.value = text;
  product.focus();
  showHint("Correct the words if needed, then press Enter.");
}
find("#mic").addEventListener("click", listen);


// ---------- Start ----------
form.addEventListener("submit", event => {
  event.preventDefault();
  if (isBusy() || recording) return;
  closeAnswers();
  takeBack();
  if (method() === "image") return searchPhoto();
  setBudget(null);
  const text = product.value.trim();
  if (!text) return product.focus();
  searchText(text);
});

// Your country: your last choice, or else the time zone of your computer
const zones = JSON.parse(find("#zones").textContent), zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const known = localStorage.country ?? Object.keys(zones).find(code => zones[code].includes(zone));
if (known && zones[known] && !find("#result h2")) country.value = known;
country.addEventListener("change", event => event.isTrusted && (localStorage.country = country.value));
showMethod();
