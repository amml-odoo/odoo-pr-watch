import { api } from "./api.js";
import { html } from "./html.js";
import { icon } from "./icons.js";

export function nudgeText(login, waited) {
  const days = waited === 1 ? "1 day" : `${waited} days`;
  return `@${login} gentle nudge: this pull request has been waiting for your review for ${days}. Could you take a look when you have a moment? Thanks!`;
}

function nudgeForm({ pr, login, body }, error) {
  return html`<form class="pw-dialog-form" novalidate>
    <div class="Box-header pw-dialog-header">
      <h2 class="Box-title" id="nudge-title">Nudge ${login}</h2>
      <button type="button" class="btn-octicon" data-action="close" aria-label="Close">${icon("x")}</button>
    </div>
    <div class="Box-body pw-dialog-body">
      ${error ? html`<div class="flash flash-error pw-dialog-flash">${error}</div>` : ""}
      <p class="pw-nudge-target">
        Comment on <a href="${pr.url}" target="_blank" rel="noopener noreferrer">${pr.repo}#${pr.number}</a>: ${pr.title}
      </p>
      <div class="form-group">
        <div class="form-group-header"><label for="nudge-body">Comment</label></div>
        <div class="form-group-body">
          <textarea id="nudge-body" name="body" class="form-control input-block pw-nudge-body" maxlength="2000" required>${body}</textarea>
        </div>
      </div>
      <p class="note">Posted on GitHub from your account. ${login} gets a GitHub notification.</p>
    </div>
    <div class="Box-footer pw-dialog-footer">
      <span class="pw-dialog-path"></span>
      <button type="button" class="btn" data-action="close">Cancel</button>
      <button type="submit" class="btn btn-primary">Post comment</button>
    </div>
  </form>`;
}

export function initNudges({ dialog, onPosted }) {
  let target = null;

  const show = (error = "") => {
    dialog.innerHTML = nudgeForm(target, error);
  };

  dialog.addEventListener("click", (event) => {
    if (event.target === dialog || event.target.closest("button[data-action=close]")) dialog.close();
  });

  dialog.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = dialog.querySelector("button[type=submit]");
    target = { ...target, body: dialog.querySelector("textarea").value };
    if (!target.body.trim()) return show("Write a comment first");
    submit.disabled = true;
    try {
      const result = await api.nudge(target.pr.id, target.login, target.body);
      dialog.close();
      onPosted(result, target.login);
    } catch (error) {
      show(error.message);
    }
  });

  return {
    open(pr, login, waited) {
      target = { pr, login, body: nudgeText(login, waited) };
      show();
      dialog.showModal();
      dialog.querySelector("textarea").focus();
    },
  };
}
