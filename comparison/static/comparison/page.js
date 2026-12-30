/*
The search and its results: the loading state, the filter of the table, "A vs B" and the second currency.
ask.js decides WHAT to search (link, text, photo, voice). look.js: heading, light and dark.
Without JavaScript the page still works: the form sends normally, and the details of all shops are open.
*/
import { countUp } from "./look.js";

const find = selector => document.querySelector(selector);
const form = find("form[method]"), wait = find("#wait"), level = find("#id_level");
let sides = [];                                  // "A vs B": the result of each product


// ---------- Loading state ----------
/** The small text of the chosen level: "Free search, about 20 seconds" */
const aboutLevel = () => level.selectedOptions[0].querySelector("small")?.textContent ?? "";

export function showHint(text = "") {
  const isWeak = level.value === "low" && find("#id_country").value !== "IN" ? ". For this country, Medium or higher finds more" : "";
  find("#hint").textContent = text || aboutLevel() + isWeak;
  find("#hint").classList.toggle("credits", level.value !== "low");
  find("#hint").classList.toggle("safe", find("#hint").textContent.includes("stays on this server"));      // a green shield
}

export function showProblem(text) {
  find("#errors").textContent = text;
}

let focused = null;
/** While we wait nothing in the form can change. Afterwards the keyboard is where it was. */
export function lock(busy) {
  if (busy) focused = document.activeElement;
  form.setAttribute("aria-busy", form.inert = busy);
  if (!busy && document.activeElement === document.body) focused?.focus({ preventScroll: true });
}
export const isBusy = () => form.getAttribute("aria-busy") === "true";

function showBusy(busy, name) {
  lock(busy);
  wait.hidden = !busy;
  find("#result").hidden = busy;
  find("#versus").hidden = busy || !sides.length;
  if (!busy) return;
  find("#errors").textContent = "";              // from the search before
  find("#id_product").setAttribute("aria-invalid", false);
  find("#asked").textContent = name;
  wait.scrollIntoView({ block: "nearest" });
}

/** messages = the same lines as in the terminal. "STEP 2: ..." means that step 1 is done. */
function showSteps(messages) {
  const steps = [...wait.querySelectorAll("li")];
  const now = Math.max(messages.filter(message => message.startsWith("STEP")).length, 1);
  steps.forEach((step, index) => step.className = index + 1 < now ? "done" : index + 1 === now ? "now" : "");
  wait.style.setProperty("--step", now);
  if (find("#now").textContent !== steps[now - 1].textContent) find("#now").textContent = steps[now - 1].textContent;
  find("#log").textContent = messages.join("\n");
}

let run = 0;                                    // "A vs B" makes two searches: only the newest one writes
async function followSearch() {
  const start = Date.now(), mine = ++run;
  showSteps([]);
  while (!wait.hidden && mine === run) {
    find("#clock").textContent = `${Math.round((Date.now() - start) / 1000)} s. ${aboutLevel()}. Keep this page open.`;
    await new Promise(done => setTimeout(done, 500));
    const answer = await fetch("progress/").catch(() => null);
    const messages = answer?.ok && (await answer.json()).messages;
    if (messages && mine === run) showSteps(messages);
  }
}


// ---------- Search without loading the page again ----------
/** Returns the new page, or null if something went wrong. */
async function askServer(name) {
  const fields = new FormData(form);
  fields.set("product", name);
  const answer = await fetch("", { method: "POST", body: fields }).catch(() => null);
  return answer?.ok ? new DOMParser().parseFromString(await answer.text(), "text/html") : null;
}

function showPage(page) {
  for (const part of ["#errors", "#result"]) find(part).replaceWith(page.querySelector(part));
  document.title = page.title;
  const isWrong = Boolean(find(".errorlist"));
  find("#id_product").setAttribute("aria-invalid", isWrong);
  find(isWrong ? "#id_product" : "#result h2").focus({ preventScroll: true });
  if (isWrong) return;
  showResult();
  find("#result").scrollIntoView();
  countUp(find(".price"));
}

/** After every change of #result */
function showResult() {
  hideReadMore();
  showSecondCurrency();
}

async function searchOne(name) {
  showBusy(true, name);
  followSearch();
  const page = await askServer(name);
  showBusy(false);
  return page;
}

/** Search one product by its name or link, and show the results. */
export async function search(name) {
  if (isBusy()) return;
  sides = [];
  const page = await searchOne(name);
  if (page) return showPage(page);
  find("#result").textContent = "";
  showProblem("The search stopped. Look at the terminal for the reason, then try again.");
}


// ---------- "A vs B": one normal search for each, then a card for each above the results ----------
export async function searchVersus(names) {
  if (isBusy()) return;
  sides = [];
  const pages = [];
  for (const name of names) {
    const page = await searchOne(name);
    if (page?.querySelector("#result h2")) pages.push({ name, title: page.title, result: page.querySelector("#result") });
  }
  if (!pages.length) find("#result").textContent = "";
  if (!pages.length) return showProblem("We found nothing for these products. Try the brand and model of each.");
  sides = pages;
  if (pages.length < names.length) showProblem(`We could not find: ${names.filter(name => !pages.some(side => side.name === name)).join(", ")}`);
  find("#versus").replaceChildren(...sides.map(makeSide));
  find("#versus").hidden = false;
  showSide(0);
  find("#versus").scrollIntoView();
}

function makeSide(side, index) {
  const button = document.createElement("button"), best = side.result.querySelector('.price, [data-group="0"] .money b'), score = side.result.querySelector(".score b");
  const line = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });
  button.type = "button";
  button.className = "card";
  button.dataset.side = index;
  button.append(line("small", side.name), line("b", best ? best.textContent : "No price"), line("span", score ? score.textContent : "No rating"));
  return button;
}

function showSide(index) {
  for (const button of find("#versus").children) button.setAttribute("aria-pressed", button.dataset.side === String(index));
  find("#result").replaceWith(sides[index].result);
  document.title = sides[index].title;
  showResult();
}


// ---------- Second currency: only a hint next to the real price ----------
let rates = null;

async function showSecondCurrency() {
  const also = find("#also"), note = find("#rate-note");
  if (!also) return;
  if (localStorage.also && !also.value && [...also.options].some(option => option.value === localStorage.also)) also.value = localStorage.also;
  document.querySelectorAll(".about").forEach(old => old.remove());
  note.hidden = !also.value;
  if (!also.value) return;
  rates ??= await fetch("rates/").then(answer => answer.json()).catch(() => null);
  if (!rates?.rates?.[also.value]) {
    rates = null;                                // try again next time
    note.textContent = "Exchange rates are not available right now. The real prices are correct.";
    return;
  }
  document.querySelectorAll(".about").forEach(old => old.remove());           // it can run twice while we wait for the rates
  const format = new Intl.NumberFormat(also.value === "INR" ? "en-IN" : "en", { style: "currency", currency: also.value, maximumFractionDigits: 0 });
  for (const box of document.querySelectorAll("#result [data-amount][data-currency]")) {
    const from = rates.rates[box.dataset.currency], amount = Number(box.dataset.amount);
    if (!from || !amount) continue;
    const text = Object.assign(document.createElement("small"), { className: "about", textContent: `about ${format.format(amount / from * rates.rates[also.value])}` });
    box.matches(".price") ? box.after(text) : box.append(text);
  }
  const source = Object.assign(document.createElement("a"), { href: rates.source_url, textContent: rates.source, target: "_blank", rel: "noopener" });
  note.replaceChildren(`Approximate, with the exchange rate of ${rates.date} from `, source, ". Shipping, import tax and card fees are not included.");
}


// ---------- Results ----------
const getRows = () => [...document.querySelectorAll("tbody[data-group]")];

function filterRows() {
  const words = find("#filter").value.trim().toLowerCase();
  const inStock = find("#in-stock")?.getAttribute("aria-pressed") === "true";
  for (const row of getRows()) {
    row.hidden = !row.querySelector("th").textContent.toLowerCase().includes(words) || (inStock && row.dataset.stock !== "In stock");
  }
  const all = getRows().length, count = getRows().filter(row => !row.hidden).length;
  find("#empty").hidden = count > 0;
  find("#count").textContent = count < all ? `${count} of ${all} shops` : `${all} shops found`;
}

/** Prices that we are not sure about, and shops that are sold out, always stay at the bottom (data-group). */
function sortRows() {
  const button = find("#sort span"), way = button.textContent === "Low to High" ? -1 : 1;
  button.textContent = way === 1 ? "Low to High" : "High to Low";
  const rows = getRows().sort((a, b) => a.dataset.group - b.dataset.group || way * (a.dataset.amount - b.dataset.amount));
  rows.forEach((row, index) => row.style.setProperty("--row", index));
  find("table").append(...rows, find("#empty"));
}

function openRow(row) {
  const isOpen = row.classList.toggle("is-open");
  row.querySelector(".open button").setAttribute("aria-expanded", isOpen);
}

/** The tabs above the reviews. value = which groups to show: "*" or ".comments" */
function showTab(tab) {
  const box = find("#reviews");
  for (const button of tab.parentElement.children) button.setAttribute("aria-pressed", button === tab);
  for (const group of box.querySelectorAll(":scope > section")) group.hidden = !group.matches(tab.value);
  box.classList.add("restart");                  // all cards come in again, one after the other
  box.offsetWidth;                               // (the browser must notice the class before it goes away)
  box.classList.remove("restart");
}

/** Only texts that are longer than 4 lines need "Read more". */
function hideReadMore() {
  for (const button of document.querySelectorAll(".more")) {
    const text = button.previousElementSibling;
    button.hidden = text.scrollHeight <= text.clientHeight;
  }
}

function readMore(button) {
  const open = button.getAttribute("aria-expanded") !== "true";
  button.setAttribute("aria-expanded", open);
  button.firstElementChild.textContent = open ? "Show less" : "Read more";
}

document.addEventListener("click", event => {
  const button = event.target.closest("button"), row = event.target.closest(".shop"), video = event.target.closest(".videos .whole");
  if (button?.dataset.side) showSide(Number(button.dataset.side));
  if (button?.id === "sort") sortRows();
  if (button?.id === "in-stock") {
    button.setAttribute("aria-pressed", button.getAttribute("aria-pressed") !== "true");
    filterRows();
  }
  if (row && !event.target.closest("a")) openRow(row.parentElement);
  if (button?.closest(".tabs")) showTab(button);
  if (button?.matches(".more")) readMore(button);
  if (video && !event.ctrlKey && !event.metaKey) {         // the popup, instead of going to YouTube at once
    event.preventDefault();
    video.closest("li").querySelector("dialog").showModal();
  }
  if (event.target.matches("dialog")) event.target.close();          // a click beside the popup
});
document.addEventListener("input", event => event.target.id === "filter" && filterRows());

// YouTube can refuse to show a picture. Then the empty box stays
document.addEventListener("error", event => event.target.matches?.("img:not(#preview)") && event.target.remove(), true);

document.addEventListener("change", event => {
  if (event.target.id !== "also") return;
  localStorage.also = event.target.value;
  showSecondCurrency();
});
level.addEventListener("change", () => showHint());
showHint();
