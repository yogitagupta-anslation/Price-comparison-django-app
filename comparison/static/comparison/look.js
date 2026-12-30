/* The look that all pages share: the moving heading, light and dark, the light on the cards, and numbers that count up. */
import { techText } from "./tech-text.js";

const find = selector => document.querySelector(selector), root = document.documentElement;
export const isCalm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const heading = techText(find("h1"), { align: "center", margin: 16, intro: "metrics" });


// ---------- Light or dark ----------
function showTheme() {
  const isDark = root.dataset.theme === "dark";
  heading.accentColor = isDark ? "#7f9dff" : "#3d6bff";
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
showTheme();


// ---------- Cards and numbers ----------
// The light on the cards follows the mouse (style.css draws it)
document.addEventListener("pointermove", event => {
  for (const card of document.querySelectorAll(".card")) {
    const box = card.getBoundingClientRect();
    if (box.bottom < 0 || box.top > innerHeight) continue;                    // not on the screen
    card.style.setProperty("--x", event.clientX - box.left + "px");
    card.style.setProperty("--y", event.clientY - box.top + "px");
  }
});

/** A number counts up: ₹1,51,191 ... ₹1,67,990.   from = 0.9 starts at 90 percent */
export function countUp(box, from = 0.9) {
  if (!box || isCalm) return;
  const text = box.textContent, number = parseFloat(text.replace(/[^\d.]/g, "")), start = performance.now() + 300;
  requestAnimationFrame(function step(now) {
    const left = 1 - Math.min(Math.max(now - start, 0) / 900, 1);
    box.textContent = left ? text.replace(/[\d.,]+/, Math.round(number * (1 - (1 - from) * left ** 3)).toLocaleString("en-IN")) : text;
    if (left) requestAnimationFrame(step);
  });
}
