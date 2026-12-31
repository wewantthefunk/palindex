"use strict";

/* Adding, downloading and deleting CSV collections. Uses helpers from search.js. */

const PREVIEW_BYTES = 256 * 1024;

const [add, dialog, addForm, file, fileError, details, preview, keyChoices, nameInput, nameNote,
  addStatus, submit, cancel, manage, download, remove] = [
  "add", "add-dialog", "add-form", "file", "file-error", "details", "preview", "key-choices", "name",
  "name-note", "add-status", "submit", "cancel", "manage", "download", "remove",
].map(element);

let uploading = false;

const chosenKeys = () => [...keyChoices.querySelectorAll("input:checked")].map((input) => input.value);
const existing = () => collections.find((item) => item.name === nameInput.value.trim());

function showManage() {
  const collection = currentCollection();
  manage.hidden = !collection;
  if (collection) download.href = `/collections/${encodeURIComponent(collection.name)}/csv`;
}

function updateForm() {
  const old = existing();
  const name = nameInput.value.trim();
  const nameFits = /^[\p{L}\p{N}_][\p{L}\p{N}_.-]*$/u.test(name);
  nameNote.textContent = old ? `This replaces the ${plural(old.records, "record")} already in ${old.name}.`
    : name && !nameFits ? "Use only letters, digits, dots, dashes and underscores." : "";
  submit.textContent = old ? `Replace ${old.name}` : "Add collection";
  submit.disabled = uploading || details.hidden || !chosenKeys().length || !nameFits;
}

function resetDialog() {
  addForm.reset();
  details.hidden = true;
  fileError.textContent = addStatus.textContent = "";
  addStatus.classList.remove("error");
  updateForm();
}

function showPreview({ columns, rows }) {
  const table = document.createElement("table");
  const headings = table.createTHead().insertRow();
  for (const column of columns) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = column;
    headings.append(cell);
  }
  const tableBody = table.createTBody();
  for (const values of rows) {
    const row = tableBody.insertRow();
    for (const value of values) {
      row.insertCell().textContent = value.length > 80 ? `${value.slice(0, 80)}…` : value;
    }
  }
  preview.replaceChildren(table);

  // A column needs a name of its own to be a key.
  const names = columns.map((column) => column.toLowerCase());
  const usable = columns.filter((column, i) => column && names.indexOf(names[i]) === names.lastIndexOf(names[i]));
  keyChoices.replaceChildren(...usable.map((column, i) => {
    const label = document.createElement("label");
    const input = document.createElement("input");
    Object.assign(input, { type: "checkbox", value: column, checked: i === 0 });
    label.append(input, column);
    return label;
  }));
}

async function chooseFile() {
  details.hidden = true;
  fileError.textContent = addStatus.textContent = "";
  updateForm();
  const chosen = file.files[0];
  if (!chosen) return;
  if (chosen.size > maxUploadBytes) {
    fileError.textContent = `This file is larger than ${Math.floor(maxUploadBytes / 1024 / 1024)} MB.`;
    return;
  }
  try {
    const partial = chosen.size > PREVIEW_BYTES ? 1 : 0;
    const data = await getJson(`/preview?partial=${partial}`, {
      method: "POST", body: chosen.slice(0, PREVIEW_BYTES),
    });
    if (file.files[0] !== chosen) return; // another file was chosen meanwhile
    if (data.columns.length === 1 && /[;\t]/.test(data.columns[0])) {
      throw new Error("The columns in this file aren't separated by commas. Save it as a comma-separated CSV and try again.");
    }
    if (!data.rows.length) throw new Error("This file has column names but no rows.");
    showPreview(data);
    nameInput.value = chosen.name.replace(/\.[^.]*$/, "")
      .replace(/[^\p{L}\p{N}_.-]+/gu, "-").replace(/^[-.]+|-+$/g, "");
    details.hidden = false;
  } catch (error) {
    fileError.textContent = error.message;
  }
  updateForm();
}

async function upload() {
  const params = new URLSearchParams(chosenKeys().map((key) => ["key", key]));
  if (existing()) params.set("replace", "1");
  const name = nameInput.value.trim();
  uploading = true;
  addStatus.classList.remove("error");
  addStatus.textContent = "Indexing… A large file can take a while.";
  updateForm();
  try {
    const added = await getJson(`/collections/${encodeURIComponent(name)}?${params}`, {
      method: "PUT", body: file.files[0],
    });
    await loadCollections();
    const skipped = added.skipped
      ? ` ${plural(added.skipped, "row")} had no ${added.keys[0]} and ${added.skipped === 1 ? "was" : "were"} skipped.` : "";
    if (dialog.open) dialog.close();
    chooseScope(added.name);
    showStatus(`Added ${plural(added.records, "record")} to ${added.name}.${skipped}`);
    text.focus();
  } catch (error) {
    addStatus.classList.add("error");
    addStatus.textContent = error.message;
    if (!dialog.open) showStatus(`${name} was not added. ${error.message}`, true);
  }
  uploading = false;
  updateForm();
}

add.addEventListener("click", () => {
  if (!uploading) resetDialog();
  dialog.showModal();
});
cancel.addEventListener("click", () => dialog.close());
file.addEventListener("change", chooseFile);
addForm.addEventListener("input", updateForm);
addForm.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!submit.disabled) upload();
});

remove.addEventListener("click", async () => {
  const { name, records } = currentCollection();
  if (!confirm(`Delete ${name} and its ${plural(records, "record")}? This can't be undone.`)) return;
  try {
    await getJson(`/collections/${encodeURIComponent(name)}`, { method: "DELETE" });
    await loadCollections();
    chooseScope("");
    showStatus(`Deleted ${name}.`);
  } catch (error) {
    showStatus(error.message, true);
  }
});
