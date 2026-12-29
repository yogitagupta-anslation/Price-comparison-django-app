/*
Everything that happens in the browser: the moving heading, light and dark, the loading state, and the filter of the table.
Without JavaScript the page still works: the form sends normally, and the details of all shops are open.
*/
import { techText } from "./tech-text.js";

const find = selector => document.querySelector(selector);
const root = document.documentElement, form = find("form"), wait = find("#wait"), level = find("#id_level");
const isCalm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const heading = techText(find("h1"), { align: "center", margin: 16, intro: "metrics" });


// ---------- Light or dark ----------
function showTheme() {
  const isDark = root.dataset.theme === "dark";
  heading.accentColor = isDark ? "#fbbf24" : "#b45309";
  find("#theme").setAttribute("aria-pressed", isDark);
}

function changeTheme() {
  root.dataset.theme = localStorage.theme = root.dataset.theme === "dark" ? "light" : "dark";
  showTheme();
}

find("#theme").addEventListener("click", () => {
  if (document.startViewTransition && !isCalm) document.startViewTransition(changeTheme);
  else changeTheme();
});


// ---------- Loading state ----------
/** The small text of the chosen level: "Free search, about 20 seconds" */
const aboutLevel = () => level.selectedOptions[0].querySelector("small")?.textContent ?? "";

function showHint() {
  find("#hint").textContent = aboutLevel();
  find("#hint").classList.toggle("credits", level.value !== "low");
}

function showBusy(busy) {
  form.setAttribute("aria-busy", busy);
  wait.hidden = !busy;
  find("#result").hidden = busy;
  if (!busy) return;
  find("#errors").textContent = "";              // from the search before
  find("#id_product").setAttribute("aria-invalid", false);
  find("#asked").textContent = find("#id_product").value;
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

async function followSearch() {
  const start = Date.now();
  showSteps([]);
  while (!wait.hidden) {
    find("#clock").textContent = `${Math.round((Date.now() - start) / 1000)} s. ${aboutLevel()}. Keep this page open.`;
    await new Promise(done => setTimeout(done, 500));
    const answer = await fetch("progress/").catch(() => null);
    if (answer?.ok) showSteps((await answer.json()).messages);
  }
}


// ---------- Search without loading the page again ----------
/** Returns the new page, or null if something went wrong. */
async function askServer() {
  const answer = await fetch("", { method: "POST", body: new FormData(form) }).catch(() => null);
  return answer?.ok ? new DOMParser().parseFromString(await answer.text(), "text/html") : null;
}

function showPage(page) {
  for (const part of ["#errors", "#result"]) find(part).replaceWith(page.querySelector(part));
  document.title = page.title;
  const isWrong = Boolean(find(".errorlist"));
  find("#id_product").setAttribute("aria-invalid", isWrong);
  find(isWrong ? "#id_product" : "#result h2").focus({ preventScroll: true });
  if (isWrong) return;
  find("#result").scrollIntoView();
  countUp(find(".price"));
  hideReadMore();
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (!wait.hidden) return;                      // a search is already running
  showBusy(true);
  followSearch();
  const page = await askServer();
  showBusy(false);
  if (page) return showPage(page);
  find("#result").textContent = "";
  find("#errors").textContent = "The search stopped. Look at the terminal for the reason, then try again.";
});


// ---------- Results ----------
/** The lowest price counts up: ₹1,51,191 ... ₹1,67,990 */
function countUp(box) {
  if (!box || isCalm) return;
  const text = box.textContent, price = parseFloat(text.replace(/[^\d.]/g, "")), start = performance.now() + 300;
  requestAnimationFrame(function step(now) {
    const left = 1 - Math.min(Math.max(now - start, 0) / 900, 1);
    box.textContent = left ? text.replace(/[\d.,]+/, Math.round(price * (1 - 0.1 * left ** 3)).toLocaleString("en-IN")) : text;
    if (left) requestAnimationFrame(step);
  });
}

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

// The light on the cards follows the mouse (style.css draws it)
document.addEventListener("pointermove", event => {
  for (const card of document.querySelectorAll(".card")) {
    const box = card.getBoundingClientRect();
    if (box.bottom < 0 || box.top > innerHeight) continue;                    // not on the screen
    card.style.setProperty("--x", event.clientX - box.left + "px");
    card.style.setProperty("--y", event.clientY - box.top + "px");
  }
});

// YouTube can refuse to show a picture. Then the empty box stays
document.addEventListener("error", event => event.target.matches?.("img") && event.target.remove(), true);

level.addEventListener("change", showHint);
showHint();
showTheme();
