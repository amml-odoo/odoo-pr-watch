async function request(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.error || `${response.status} ${response.statusText}`);
    error.errors = payload.errors;
    throw error;
  }
  return payload;
}

const snoozePath = (id) => `/api/prs/${encodeURIComponent(id)}/snooze`;

export const api = {
  state: () => request("GET", "/api/state"),
  poll: () => request("POST", "/api/poll"),
  update: () => request("POST", "/api/update"),
  dismissChangelog: () => request("POST", "/api/changelog/dismiss"),
  snooze: (id, days) => request("PUT", snoozePath(id), { days }),
  unsnooze: (id) => request("DELETE", snoozePath(id)),
  ignoreCheck: (id, check, ignored) =>
    request("PUT", `/api/prs/${encodeURIComponent(id)}/ignored-checks`, { check, ignored }),
  nudge: (id, login, body) => request("POST", `/api/prs/${encodeURIComponent(id)}/nudge`, { login, body }),
  settings: () => request("GET", "/api/config"),
  saveSettings: (values) => request("PUT", "/api/config", { values }),
};
