/* The API keys page: the numbers of the providers, and the window to add, replace, test, rename or remove a key. (look.js: heading, light and dark) */
import { countUp } from "./look.js";

const find = selector => document.querySelector(selector);
const apis = find("#apis"), dialog = find("dialog"), form = find("dialog form");

// ---------- Ask the providers ----------
async function loadUsage() {
  apis.setAttribute("aria-busy", true);
  find("#refresh").disabled = true;
  find("#checked").textContent = "Asking the providers…";
  try {
    const reply = await fetch("usage/");
    if (reply.status === 403) return location.reload();          // the login is over
    if (!reply.ok) throw new Error();
    apis.innerHTML = await reply.text();
  } catch {
    find("#checked").textContent = "Could not check. Is the server running?";
  }
  find("#refresh").disabled = false;
  apis.setAttribute("aria-busy", false);
}
countUp(find(".price"), 0);
setTimeout(loadUsage, 1300);                    // first the rows appear and the number counts up


// ---------- The window for one key ----------
// action: [title, text of the button]
const windows = {
  add: ["New key for {api}", "Save key"], replace: ["Replace “{label}” of {api}", "Save key"], test: ["Test “{label}” of {api}", "Test again"],
  rename: ["Rename “{label}” of {api}", "Save name"], remove: ["Remove “{label}” of {api}?", "Remove key"],
};
let closed = 0;                                 // an answer for a window that was closed is ignored
let pressed = "";                               // the button that opened the window

function makeField(name, text, options) {
  const label = document.createElement("label"), input = document.createElement("input");
  Object.assign(input, { name, required: true, autocomplete: "off", spellcheck: false, ...options });
  label.append(text, input);
  return label;
}

apis.addEventListener("click", event => {
  if (event.target.closest("#refresh")) return loadUsage();
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const { api, keys, page } = button.closest("[data-api]").dataset, action = button.dataset.action;
  const { slot = "1", label = "" } = button.closest("[data-slot]")?.dataset ?? {};
  const isNew = action === "add" || action === "replace", [title, send] = windows[action];
  pressed = `[data-api="${api}"] ${action === "add" ? "" : `[data-slot="${slot}"] `}[data-action="${action}"]`;
  form.reset();
  form.elements.api.value = api;
  form.elements.action.value = action;
  form.elements.slot.value = slot;
  find("#new-key").textContent = title.replace("{label}", () => label).replace("{api}", () => api);
  find("#key-page").href = page;
  find("#help").hidden = !isNew;
  find("#answer").className = "";
  find("#answer").textContent = action === "remove" ? "The key is deleted from .env.local on this computer. This cannot be undone." : "";
  find("#fields").replaceChildren(...isNew ? keys.split(" ").map(name => makeField(name, name, { type: "password" }))
    : action === "rename" ? [makeField("label", "Name", { value: label, maxLength: 30 })] : []);
  find("form .button").textContent = send;
  dialog.showModal();
  (find("#fields input") ?? find("form .button")).focus();
  if (action === "test") form.requestSubmit();
});

find(".cross").addEventListener("click", () => dialog.close());
dialog.addEventListener("click", event => event.target === dialog && dialog.close());
dialog.addEventListener("close", () => {
  closed++;
  form.querySelector("[type=submit]").disabled = false;
  find("#fields").replaceChildren();            // the typed key does not stay in the page
  find(pressed)?.focus();
});

form.addEventListener("submit", async event => {
  event.preventDefault();
  const button = form.querySelector("[type=submit]"), answer = find("#answer"), before = closed;
  button.disabled = true;
  answer.className = "";
  answer.textContent = "One moment…";
  try {
    const reply = await fetch(form.getAttribute("action"), { method: "POST", body: new FormData(form) });
    if (reply.status === 403) return location.reload();
    const { saved, message } = await reply.json();
    if (before !== closed) return loadUsage();
    answer.className = saved ? "good" : "wrong";
    answer.textContent = message;
    if (form.elements.action.value === "test") loadUsage();
    else if (saved) {
      find("#fields").replaceChildren();
      button.hidden = true;
      dialog.addEventListener("close", () => button.hidden = false, { once: true });
      loadUsage();
    }
  } catch {
    if (before !== closed) return;
    answer.className = "wrong";
    answer.textContent = "That did not work. Is the server running?";
  }
  button.disabled = false;
});
