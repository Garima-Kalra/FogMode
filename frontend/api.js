// Real backend client. Endpoints and fields follow docs/contracts.md section 5.
window.createHttpApi = function createHttpApi(baseUrl) {
  const root = baseUrl.replace(/\/+$/, "");

  async function request(path, options) {
    let response;
    try {
      response = await fetch(root + path, options);
    } catch {
      throw new Error("Can't reach the Fog Mode API. Check your connection and the API address.");
    }
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(body.error?.message || `The API returned an error (${response.status}).`);
    }
    return body;
  }

  const send = (method, payload) => ({
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  return {
    now: () => Date.now(),
    listTrains: async () => (await request("/trains")).trains,
    createTrip: (trip) => request("/trips", send("POST", trip)),
    getTrip: (id) => request(`/trips/${encodeURIComponent(id)}`),
    stopTrip: (id) =>
      request(`/trips/${encodeURIComponent(id)}/status`, send("PATCH", { lifecycleStatus: "STOPPED" })),
  };
};
