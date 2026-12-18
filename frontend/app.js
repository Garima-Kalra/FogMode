(function () {
  "use strict";

  const config = window.FOGMODE_CONFIG;
  const useMock = !config.apiBaseUrl || new URLSearchParams(location.search).has("mock");
  const api = useMock ? window.createMockApi() : window.createHttpApi(config.apiBaseUrl);

  const $ = (id) => document.getElementById(id);
  const MINUTE = 60_000;
  const STATES = { ON_TRACK: "On track", AT_RISK: "At risk", LIKELY_MISSED: "Likely missed" };
  const ENDED = {
    STOPPED: "You stopped watching this trip.",
    COMPLETED: "This journey is finished.",
    EXPIRED: "This trip is over, so we've stopped watching it.",
  };

  let trains = [];
  let timer = null;
  let current = null; // { id, trip, trains, version }

  // ---- Formatting -----------------------------------------------------------
  const place = (name) => name.toLowerCase().replace(/(^|[\s-])\S/g, (c) => c.toUpperCase());
  const clock = (value) => `${new Date(value).toISOString().slice(11, 16)}`;
  const minutes = (n) => `${Math.round(n)} ${Math.round(n) === 1 ? "minute" : "minutes"}`;
  const minutesBetween = (from, to) => (Date.parse(to) - Date.parse(from)) / MINUTE;
  function percent(p) {
    if (p < 0.01) return "under 1%";
    if (p > 0.99) return "over 99%";
    return `${Math.round(p * 100)}%`;
  }
  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }
  function showProblem(message) {
    $("problem").textContent = message || "";
    $("problem").hidden = !message;
  }

  // ---- Registration ---------------------------------------------------------
  const chosen = (name) => document.querySelector(`input[name="${name}"]:checked`)?.value;

  function renderBoard(container, name, options, { time, where }, emptyText) {
    const previous = chosen(name);
    const rows = options.map((train) => {
      const row = el("label");
      const radio = Object.assign(el("input"), {
        type: "radio", name, value: train.trainId, required: true, checked: train.trainId === previous,
      });
      const gone = Date.parse(train.expectedDeparture) < api.now();
      row.append(
        radio,
        el("span", clock(train[time]), "time"),
        el("span", where(train)),
        el("span", `${train.trainId}, platform ${train.platform}${gone ? ", already left" : ""}`, "meta"),
      );
      return row;
    });
    container.replaceChildren(...(rows.length ? rows : [el("p", emptyText)]));
  }

  function renderForm() {
    const station = $("station").value;
    const here = trains.filter((train) => train.station === station);
    renderBoard(
      $("first-trains"), "first",
      here.filter((train) => train.origin !== station),
      { time: "expectedArrival", where: (train) => `from ${place(train.origin)}` },
      "No trains arrive at this station.",
    );
    renderConnections();
  }

  // Separate from renderForm so that choosing a first train keeps keyboard focus on it.
  function renderConnections() {
    const station = $("station").value;
    const here = trains.filter((train) => train.station === station);
    const first = here.find((train) => train.trainId === chosen("first"));
    renderBoard(
      $("second-trains"), "second",
      first ? here.filter((train) =>
        train.destination !== station && train.trainId !== first.trainId &&
        train.scheduledDeparture >= first.scheduledArrival) : [],
      { time: "expectedDeparture", where: (train) => `to ${place(train.destination)}` },
      first ? "No trains leave after this one arrives." : "Choose your first train to see connections.",
    );
  }

  async function openRegistration() {
    $("dashboard").hidden = true;
    $("mock-controls").hidden = true;
    $("register").hidden = false;
    document.title = "Fog Mode: will you make your connection?";
    try {
      trains = await api.listTrains();
      showProblem(trains.length ? "" : "The timetable is empty. Seed it, then reload this page.");
    } catch (error) {
      showProblem(error.message);
      return;
    }
    const stations = [...new Set(trains.map((train) => train.station))];
    $("station").replaceChildren(...stations.map((name) =>
      Object.assign(el("option", place(name)), { value: name })));
    $("station-field").hidden = stations.length < 2;
    renderForm();
  }

  async function submitTrip(event) {
    event.preventDefault();
    const second = trains.find((train) =>
      train.trainId === chosen("second") && train.station === $("station").value);
    if (!second) {
      showProblem("Choose the train you change to.");
      return;
    }
    const button = event.submitter || $("trip-form").querySelector("button");
    button.disabled = true;
    try {
      const { tripId } = await api.createTrip({
        firstTrainId: chosen("first"),
        secondTrainId: second.trainId,
        connectionStation: second.station,
        destination: second.destination,
        email: $("email").value.trim(),
        walkingTime: Number($("walk").value),
      });
      showProblem("");
      location.hash = `trip=${tripId}`;
    } catch (error) {
      showProblem(error.message);
    } finally {
      button.disabled = false;
    }
  }

  // ---- Dashboard ------------------------------------------------------------
  function summarise(trip) {
    if (trip.lifecycleStatus !== "ACTIVE") return ENDED[trip.lifecycleStatus];
    if (trip.pMiss == null) return "Working out your chances. This can take up to a minute.";
    const spare = trip.connectionMargin;
    const time = spare >= 0.5 ? `About ${minutes(spare)} to spare after the walk.`
      : spare <= -0.5 ? `You'd reach the platform about ${minutes(-spare)} too late.`
        : "You'd reach the platform just as the train leaves.";
    return `${time} Chance of missing it: ${percent(trip.pMiss)}.`;
  }

  const updateAge = (train) =>
    train?.lastEventTime ? Math.max(0, (api.now() - Date.parse(train.lastEventTime)) / MINUTE) : null;

  // Mirrors spread() in src/risk/model.py, only to draw the width of the fog. P(miss) itself
  // always comes from the backend.
  const spread = (age, noUpdate) => (age == null ? noUpdate : Math.min(15, 2 + 0.25 * age));

  function renderChart() {
    if (!current?.trip) return;
    const { trip, first, second } = current;
    const arrival = Date.parse(trip.firstTrainExpectedArrival) / MINUTE;
    const departure = Date.parse(trip.secondTrainExpectedDeparture) / MINUTE;
    const ready = clock((arrival + trip.walkingTime) * MINUTE);
    window.renderFogChart($("chart"), {
      arrival, departure, walk: trip.walkingTime,
      sd: Math.max(0.5, Math.hypot(
        spread(updateAge(first), 4), spread(updateAge(second), 0), trip.walkingTimeStdDev)),
      arriveLabel: `${trip.firstTrainId} arrives ${clock(trip.firstTrainExpectedArrival)}`,
      readyLabel: `You reach the platform ${ready}`,
      departLabel: `${trip.secondTrainId} leaves ${clock(trip.secondTrainExpectedDeparture)}`,
      description: `You are expected at the platform at ${ready}. ` +
        `${trip.secondTrainId} leaves at ${clock(trip.secondTrainExpectedDeparture)}.`,
    });
  }

  function trainRow(id, train, scheduledKey, expected) {
    const row = el("tr");
    row.append(el("td", id));
    row.append(el("td", train ? clock(train[scheduledKey]) : "Unknown"));
    const cell = el("td", clock(expected));
    const late = train ? Math.round(minutesBetween(train[scheduledKey], expected)) : 0;
    if (late > 0) cell.append(el("span", ` ${late} min late`, "late"));
    if (late < 0) cell.append(` ${-late} min early`);
    row.append(cell, el("td", train?.platform ?? "Unknown"));
    const age = updateAge(train);
    row.append(el("td", age == null ? "None yet, using timetable" : age < 1 ? "Just now" : `${minutes(age)} ago`));
    return row;
  }

  function renderDashboard() {
    const { trip, first, second } = current;
    const active = trip.lifecycleStatus === "ACTIVE";
    const title = !active ? "Not watching" : trip.pMiss == null ? "Checking" : STATES[trip.state];
    $("dashboard").dataset.state = trip.pMiss == null || !active ? "" : trip.state;
    $("route").textContent =
      `${trip.firstTrainId} to ${trip.secondTrainId} at ${place(trip.connectionStation)}, ` +
      `for ${place(trip.destination)}`;
    if ($("state").textContent !== title) $("state").textContent = title;
    $("summary").textContent = summarise(trip);
    document.title = `${title}: ${trip.firstTrainId} to ${trip.secondTrainId}`;

    const option = trip.suggestedAlternative;
    $("alternative").hidden = !active || trip.state !== "LIKELY_MISSED";
    $("alternative").replaceChildren(...(option ? [
      el("strong", `Next: ${option.trainId} at ${clock(option.scheduledDeparture)}, platform ${option.platform}`),
      el("p", `To ${place(option.destination)}. Your booking hasn't changed, and we haven't checked for seats.`),
    ] : [el("strong", `No later train to ${place(trip.destination)} in the timetable`)]));

    $("chart-caption").textContent =
      "The fog shows when you might reach the platform. Red is the part where you'd be too late. " +
      "It spreads out as the last train update gets older. All times are UTC.";
    $("train-rows").replaceChildren(
      trainRow(trip.firstTrainId, first, "scheduledArrival", trip.firstTrainExpectedArrival),
      trainRow(trip.secondTrainId, second, "scheduledDeparture", trip.secondTrainExpectedDeparture),
    );
    $("trip-id").textContent = trip.tripId;
    $("checked").textContent = trip.lastEvaluatedAt
      ? `Risk last checked at ${clock(trip.lastEvaluatedAt)} UTC` : "Risk not checked yet";
    $("stop").hidden = !active;
    renderChart();
  }

  function recordChange(trip) {
    if (trip.pMiss == null || current.version === trip.stateVersion) return;
    const entry = el("li");
    entry.append(el("time", clock(trip.lastEvaluatedAt)), `${STATES[trip.state]}, ${percent(trip.pMiss)} chance of missing it`);
    $("history").prepend(entry);
    current.version = trip.stateVersion;
  }

  async function refresh() {
    clearTimeout(timer);
    const watching = current;
    if (!watching) return;
    try {
      const [trip, list] = await Promise.all([api.getTrip(watching.id), api.listTrains()]);
      if (watching !== current) return; // the user moved to another page meanwhile
      const at = (id) => list.find((t) => t.trainId === id && t.station === trip.connectionStation);
      Object.assign(current, { trip, first: at(trip.firstTrainId), second: at(trip.secondTrainId) });
      showProblem("");
      recordChange(trip);
      renderDashboard();
      $("dashboard").hidden = false;
      $("mock-controls").hidden = !useMock || trip.lifecycleStatus !== "ACTIVE";
      if (trip.lifecycleStatus !== "ACTIVE") return;
    } catch (error) {
      if (watching !== current) return;
      showProblem(watching.trip ? `${error.message} Showing the last known status and trying again.` : error.message);
    }
    clearTimeout(timer);
    timer = setTimeout(refresh, config.pollSeconds * 1000);
  }

  async function stopWatching() {
    $("stop").disabled = true;
    try {
      await api.stopTrip(current.id);
      await refresh();
    } catch (error) {
      showProblem(error.message);
    } finally {
      $("stop").disabled = false;
    }
  }

  // ---- Navigation -----------------------------------------------------------
  function route() {
    clearTimeout(timer);
    showProblem("");
    const id = new URLSearchParams(location.hash.slice(1)).get("trip");
    if (!id) {
      current = null;
      openRegistration();
      return;
    }
    current = { id, trip: null, version: null };
    $("register").hidden = true;
    $("dashboard").hidden = true;
    $("history").replaceChildren();
    scrollTo(0, 0);
    refresh();
  }

  if (useMock) {
    $("mode").append(". ", el("b", "Mock data, not connected to AWS"));
    $("email-note").textContent = "No emails are sent in mock mode.";
  }
  $("station").addEventListener("change", renderForm);
  $("first-trains").addEventListener("change", renderConnections);
  $("trip-form").addEventListener("submit", submitTrip);
  $("stop").addEventListener("click", stopWatching);
  $("mock-controls").addEventListener("click", ({ target }) => {
    if (!current?.trip) return;
    if (target.dataset.delay) api.controls.reportDelay(current.trip.firstTrainId, Number(target.dataset.delay));
    else if (target.dataset.skip) api.controls.skipMinutes(Number(target.dataset.skip));
    else return;
    refresh();
  });
  addEventListener("resize", renderChart);
  addEventListener("hashchange", route);
  route();
})();
