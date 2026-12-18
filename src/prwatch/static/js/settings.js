import { api } from "./api.js";
import { html } from "./html.js";
import { icon } from "./icons.js";
import { effectiveTheme, systemTheme } from "./theme.js";

export function settingsForm(settings, errors = {}, message = "") {
  const sections = [...new Set(settings.fields.map((field) => field.section))];
  return html`<form class="pw-dialog-form" novalidate>
    <div class="Box-header pw-dialog-header">
      <h2 class="Box-title" id="settings-title">Settings</h2>
      <button type="button" class="btn-octicon" data-action="close" aria-label="Close settings">${icon("x")}</button>
    </div>
    <div class="Box-body pw-dialog-body">
      ${message ? html`<div class="flash flash-error pw-dialog-flash">${message}</div>` : ""}
      ${sections.map((section) => sectionFields(section, settings.fields, errors))}
    </div>
    <div class="Box-footer pw-dialog-footer">
      <span class="pw-status pw-dialog-path">
        ${settings.path ? html`Saved to <code>${settings.path}</code>` : "Started without a config file: read only"}
      </span>
      <button type="button" class="btn" data-action="close">Cancel</button>
      <button type="submit" class="btn btn-primary" ${settings.path ? "" : "disabled"}>Save</button>
    </div>
  </form>`;
}

function sectionFields(section, fields, errors) {
  return html`<fieldset class="pw-section">
    <legend class="pw-legend">${section}</legend>
    ${fields.filter((field) => field.section === section).map((field) => fieldGroup(field, errors[field.key]))}
  </fieldset>`;
}

function themeLabel(theme) {
  const mode = effectiveTheme(theme);
  return html`${icon(mode === "dark" ? "moon" : "sun")}
    <span>${mode === "dark" ? "Dark" : "Light"}</span>
    ${theme === "auto" ? html`<span class="pw-theme-toggle-note">system</span>` : ""}`;
}

function themeToggle(field, id) {
  const dark = effectiveTheme(field.value) === "dark";
  return html`<input type="hidden" name="${field.key}" value="${field.value}" data-type="${field.type}" data-default="${field.default}" />
    <button
      id="${id}"
      type="button"
      class="pw-theme-toggle"
      data-action="toggle-theme"
      role="switch"
      aria-checked="${dark ? "true" : "false"}"
      aria-describedby="${id}-hint"
    >${themeLabel(field.value)}</button>`;
}

function defaultLabel(field) {
  if (field.default === "") return "empty";
  return field.choices?.find((choice) => choice.value === field.default)?.label ?? String(field.default);
}

function choiceSelect(field, id) {
  return html`<select id="${id}" name="${field.key}" class="form-select" data-type="choice" data-default="${field.default}" aria-describedby="${id}-hint">
    ${field.choices.map((choice) => html`<option value="${choice.value}" ${choice.value === field.value ? "selected" : ""}>${choice.label}</option>`)}
  </select>`;
}

function fieldGroup(field, error) {
  const id = `setting-${field.key}`;
  const number = field.type === "number";
  const changed = field.value !== field.default;
  const defaultText = defaultLabel(field);
  return html`<div class="form-group ${error ? "errored" : ""}">
    <div class="form-group-header"><label for="${id}">${field.label}</label></div>
    <div class="form-group-body">
      ${field.key === "theme" ? themeToggle(field, id) : field.type === "choice" ? choiceSelect(field, id) : html`<input
        id="${id}"
        name="${field.key}"
        class="form-control input-block ${number ? "pw-number" : ""}"
        type="${number ? "number" : "text"}"
        value="${field.value}"
        data-type="${field.type}"
        data-default="${field.default}"
        ${number ? html`min="${field.min}" max="${field.max}" step="1" inputmode="numeric"` : ""}
        ${field.editable ? "" : "readonly"}
        ${field.required ? "required" : ""}
        ${error ? html`aria-invalid="true"` : ""}
        aria-describedby="${id}-hint"
        spellcheck="false"
        autocomplete="off"
      />`}
    </div>
    ${error ? html`<p class="pw-field-error">${icon("alert")} ${error}</p>` : ""}
    <p class="note" id="${id}-hint">
      ${field.hint}
      ${changed && field.editable
        ? html`<span class="pw-default">Default: <code>${defaultText}</code>
            <button type="button" class="btn-link" data-action="reset" data-key="${field.key}">Reset</button></span>`
        : ""}
    </p>
  </div>`;
}

function readValues(form) {
  const values = {};
  for (const input of form.querySelectorAll("input[name]:not([readonly]), select[name]")) {
    values[input.name] = input.dataset.type === "number" ? Number(input.value) : input.value;
  }
  return values;
}

export function initSettings({ dialog, button, onPreview, onSaved }) {
  let settings = null;
  let saved = false;

  const show = (errors = {}, message = "") => {
    dialog.innerHTML = settingsForm(settings, errors, message);
  };

  button.addEventListener("click", async () => {
    try {
      settings = await api.settings();
    } catch (error) {
      onSaved({ error: error.message });
      return;
    }
    saved = false;
    show();
    dialog.showModal();
    dialog.querySelector("input:not([readonly])")?.focus();
  });

  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
    const action = event.target.closest("button[data-action]");
    if (!action) return;
    if (action.dataset.action === "close") dialog.close();
    if (action.dataset.action === "reset") {
      const input = dialog.querySelector(`[name="${action.dataset.key}"]`);
      input.value = input.dataset.default;
      if (input.name === "theme") return setTheme(input.value);
      input.focus();
    }
    if (action.dataset.action === "toggle-theme") {
      setTheme(effectiveTheme(dialog.querySelector('input[name="theme"]').value) === "dark" ? "light" : "dark");
    }
  });

  const setTheme = (theme) => {
    const input = dialog.querySelector('input[name="theme"]');
    const toggle = dialog.querySelector("[data-action=toggle-theme]");
    input.value = theme;
    toggle.innerHTML = themeLabel(theme);
    toggle.setAttribute("aria-checked", String(effectiveTheme(theme) === "dark"));
    toggle.focus();
    onPreview(theme);
  };

  dialog.addEventListener("close", () => {
    if (!saved) onPreview(null);
  });

  dialog.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    const submit = form.querySelector("button[type=submit]");
    const values = readValues(form);
    submit.disabled = true;
    try {
      settings = await api.saveSettings(values);
      saved = true;
      onPreview(values.theme);
      dialog.close();
      onSaved({ message: "Settings saved" });
    } catch (error) {
      settings = { ...settings, fields: settings.fields.map((field) => ({ ...field, value: values[field.key] ?? field.value })) };
      show(error.errors || {}, error.errors ? "" : error.message);
      dialog.querySelector("[aria-invalid=true]")?.focus();
    }
  });
}
