"use strict";

const PAGE_SIZE = 100;
const HEADINGS = { filename: "Filename", folder: "Folder" };
const TYPING_DELAY = 150; // milliseconds to wait for the next keystroke

const element = (id) => document.getElementById(id);
const [form, scope, text, mode, keys, status, results, head, body, more] = [
  "form", "scope", "text", "mode", "keys", "status", "results", "head", "body", "more",
].map(element);

let collections = [];
let fileCount = null; // null if no files are indexed
let maxUploadBytes = Infinity;
let limit = PAGE_SIZE;
let running = null; // the AbortController of the search in progress
let timer = null;

const currentCollection = () => collections.find((item) => item.name === scope.value);
const keyInputs = () => [...keys.querySelectorAll("input")];
const plural = (count, word) => `${count.toLocaleString()} ${word}${count === 1 ? "" : "s"}`;

/* Turn what was typed into a palindex pattern. A * typed by hand is kept as it is. */
function toPattern(value) {
  if (value.includes("*")) return value;
  return {
    contains: `*${value}*`, prefix: `${value}*`, suffix: `*${value}`, exact: value,
  }[mode.value];
}

/* The searches to run: one for the main box, and one per key that is filled in. */
function conditions() {
  const found = [];
  if (text.value) found.push({ key: null, pattern: toPattern(text.value) });
  for (const input of keyInputs()) {
    if (input.value) found.push({ key: input.name, pattern: toPattern(input.value) });
  }
  return found;
}

async function getJson(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error("Can't reach palindex. Start it with: make up");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `Something went wrong (error ${response.status}).`);
  return data;
}

function showStatus(message, isError = false) {
  status.textContent = message;
  status.classList.toggle("error", isError);
}

function clearResults() {
  results.hidden = more.hidden = true;
  body.replaceChildren();
}

/* Where a pattern matches in a value, as [start, end] pairs. */
function findSpans(value, pattern) {
  const lower = value.toLowerCase();
  if (lower.length !== value.length) return []; // positions would not line up
  const startsOpen = pattern.startsWith("*");
  const endsOpen = pattern.endsWith("*");
  const term = pattern.toLowerCase().slice(startsOpen ? 1 : 0, endsOpen ? -1 : undefined);
  if (!term) return [];
  if (!startsOpen) {
    const fits = endsOpen ? lower.startsWith(term) : lower === term;
    return fits ? [[0, term.length]] : [];
  }
  if (!endsOpen) return lower.endsWith(term) ? [[lower.length - term.length, lower.length]] : [];
  const spans = [];
  for (let at = lower.indexOf(term); at !== -1; at = lower.indexOf(term, at + term.length)) {
    spans.push([at, at + term.length]);
  }
  return spans;
}

/* Fill a cell with text, never HTML: values come from files and filenames. */
function fillCell(cell, value, patterns) {
  let position = 0;
  const spans = patterns.flatMap((pattern) => findSpans(value, pattern)).sort((a, b) => a[0] - b[0]);
  for (const [from, end] of spans) {
    const start = Math.max(from, position); // matches can overlap
    if (start >= end) continue;
    const mark = document.createElement("mark");
    mark.textContent = value.slice(start, end);
    cell.append(value.slice(position, start), mark);
    position = end;
  }
  if (position < value.length) cell.append(value.slice(position));
}

function copyButton(path) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "Copy path";
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(path);
      button.textContent = "Copied";
    } catch {
      button.textContent = "Can't copy";
    }
    setTimeout(() => { button.textContent = "Copy path"; }, 1500);
  });
  return button;
}

function showResults(data, searched) {
  const collection = data.in !== undefined;
  const columns = collection ? data.columns : ["filename", "folder"];
  const searchable = collection ? data.keys : ["filename"];

  head.replaceChildren(...columns.map((column) => {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = collection ? column : HEADINGS[column];
    return cell;
  }));
  if (!collection) head.append(document.createElement("td"));

  body.replaceChildren(...data.results.map((record) => {
    const row = document.createElement("tr");
    for (const column of columns) {
      const patterns = searchable.includes(column)
        ? searched.filter(({ key }) => key === null || key === column).map(({ pattern }) => pattern)
        : [];
      const cell = row.insertCell();
      cell.dataset.label = collection ? column : HEADINGS[column];
      fillCell(cell, record[column], patterns);
    }
    if (!collection) {
      const cell = row.insertCell();
      cell.className = "action";
      cell.append(copyButton(record.path));
    }
    return row;
  }));

  const shown = data.results.length;
  const total = plural(data.count, collection ? "record" : "file");
  results.hidden = shown === 0;
  more.hidden = shown >= data.count;
  if (data.count === 0) showStatus("Nothing matches.");
  else if (shown < data.count) showStatus(`Showing the first ${shown.toLocaleString()} of ${total}.`);
  else showStatus(`${total} found.`);
}

/* Keep the search in the address, so it survives a reload and can be bookmarked. */
function saveToAddress() {
  const params = new URLSearchParams();
  if (scope.value) params.set("in", scope.value);
  if (text.value) params.set("q", text.value);
  if (mode.value !== "contains") params.set("match", mode.value);
  for (const input of keyInputs()) if (input.value) params.set(`key.${input.name}`, input.value);
  const query = params.toString();
  history.replaceState(null, "", query ? `?${query}` : location.pathname);
}

function describeScope() {
  const collection = currentCollection();
  if (!collection && fileCount === null) {
    return "No files are indexed yet. Run make index, or add a CSV to search that instead.";
  }
  if (!collection) return "Type part of a filename.";
  return `${plural(collection.records, "record")} in ${collection.name}. Type to search.`;
}

async function search() {
  clearTimeout(timer);
  running?.abort();
  saveToAddress();
  const searched = conditions();
  if (!searched.length) {
    clearResults();
    showStatus(describeScope());
    return;
  }

  const params = new URLSearchParams({ limit });
  if (scope.value) params.set("in", scope.value);
  // With a single key, name it, so text containing = isn't taken for a key name.
  const keyNames = currentCollection()?.keys ?? [];
  const onlyKey = keyNames.length === 1 ? keyNames[0] : null;
  for (const { key, pattern } of searched) {
    const name = key ?? onlyKey;
    params.append("pattern", name === null ? pattern : `${name}=${pattern}`);
  }

  const mine = running = new AbortController();
  results.classList.add("stale");
  try {
    const data = await getJson(`/search?${params}`, { signal: mine.signal });
    if (mine.signal.aborted) return;
    showResults(data, searched);
  } catch (error) {
    if (mine.signal.aborted) return;
    clearResults();
    showStatus(error.message, true);
  }
  results.classList.remove("stale");
}

/* Show one box per key, if the collection has more than one. */
function showScope() {
  const collection = currentCollection();
  const several = collection && collection.keys.length > 1;
  element("text-label").textContent =
    several ? `Any of: ${collection.keys.join(", ")}` : collection ? collection.keys[0] : "Filename";
  keys.replaceChildren(...(several ? collection.keys : []).map((key) => {
    const label = document.createElement("label");
    label.className = "field";
    const name = document.createElement("span");
    name.textContent = `Only ${key}`;
    const input = document.createElement("input");
    Object.assign(input, { type: "search", name: key, autocomplete: "off", spellcheck: false });
    label.append(name, input);
    return label;
  }));
  keys.hidden = !several;
  showManage();
}

function searchSoon() {
  limit = PAGE_SIZE;
  clearTimeout(timer);
  timer = setTimeout(search, TYPING_DELAY);
}

form.addEventListener("submit", (event) => { event.preventDefault(); search(); });
form.addEventListener("input", (event) => {
  if (event.target instanceof HTMLInputElement) searchSoon();
});
mode.addEventListener("change", () => { limit = PAGE_SIZE; search(); });
scope.addEventListener("change", () => {
  limit = PAGE_SIZE;
  clearResults();
  showScope();
  search();
});
more.addEventListener("click", () => { limit += PAGE_SIZE; search(); });

async function loadCollections() {
  const data = await getJson("/collections");
  collections = data.collections.filter((item) => !item.error);
  fileCount = data.files;
  maxUploadBytes = data.max_upload_bytes;
  const chosen = scope.value;
  scope.replaceChildren(new Option("Files", ""), ...collections.map(({ name }) => new Option(name, name)));
  if (collections.some(({ name }) => name === chosen)) scope.value = chosen;
}

/* Switch to a collection, or to files if name is empty, with an empty search. */
function chooseScope(name) {
  scope.value = name;
  text.value = "";
  limit = PAGE_SIZE;
  clearResults();
  showScope();
  search();
}

async function start() {
  const params = new URLSearchParams(location.search);
  try {
    await loadCollections();
  } catch (error) {
    showStatus(error.message, true);
    return;
  }
  const wanted = params.get("in");
  if (collections.some(({ name }) => name === wanted)) scope.value = wanted;
  else if (fileCount === null && collections.length) scope.value = collections[0].name;
  showScope();
  // Keep anything typed while the collections were loading.
  if (!text.value) text.value = params.get("q") ?? "";
  if ([...mode.options].some(({ value }) => value === params.get("match"))) mode.value = params.get("match");
  for (const input of keyInputs()) input.value = params.get(`key.${input.name}`) ?? "";
  search();
}

// Once collections.js has loaded too.
document.addEventListener("DOMContentLoaded", start);
