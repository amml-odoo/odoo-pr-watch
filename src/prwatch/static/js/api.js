async function request(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `${response.status} ${response.statusText}`);
  return payload;
}

const snoozePath = (id) => `/api/prs/${encodeURIComponent(id)}/snooze`;

export const api = {
  state: () => request("GET", "/api/state"),
  poll: () => request("POST", "/api/poll"),
  snooze: (id, days) => request("PUT", snoozePath(id), { days }),
  unsnooze: (id) => request("DELETE", snoozePath(id)),
};
