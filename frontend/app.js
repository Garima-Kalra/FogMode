(function () {
  "use strict";

  const config = window.FOGMODE_CONFIG;
  const useMock = !config.apiBaseUrl || new URLSearchParams(location.search).has("mock");
  const api = useMock ? window.createMockApi() : window.createHttpApi(config.apiBaseUrl);

  const $ = (id) => document.getElementById(id);
  const MINUTE = 60_000;
  const STATES = {
    ON_TRACK: "Connection OK",
    AT_RISK: "Connection at risk",
    LIKELY_MISSED: "Connection likely missed",
  };
  const ENDED = {
    STOPPED: "Monitoring stopped",
    COMPLETED: "Journey completed",
    EXPIRED: "Trip expired",
  };

  let trains = [];
  let timer = null;
  let current = null; // { id, trip, first, second, version }

  // ---- Formatting -----------------------------------------------------------
  const place = (name) => (name || "").toLowerCase().replace(/(^|[\s-])\S/g, (c) => c.toUpperCase());
  const clock = (value) => new Date(value).toISOString().slice(11, 16);
  const minutesBetween = (from, to) => (Date.parse(to) - Date.parse(from)) / MINUTE;
  const signed = (n) => { const r = Math.round(n); return r > 0 ? `+${r}` : r < 0 ? `−${-r}` : "0"; };
  function percent(p) {
    if (p < 0.01) return "<1%";
    if (p > 0.99) return ">99%";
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
  // Departure-board status: "On time", "+15" (late) or "−2" (early), as rail boards show it.
  function delayCell(scheduled, expected) {
    const late = Math.round(minutesBetween(scheduled, expected));
    if (late === 0) return el("span", "On time", "ontime");
    return el("span", `${clock(expected)} ${signed(late)}`, late > 0 ? "delay" : "early");
  }

  // ---- Registration ---------------------------------------------------------
  const chosen = (name) => document.querySelector(`input[name="${name}"]:checked`)?.value;

  function renderBoard(tbody, name, options, { time, where }, emptyText) {
    const previous = chosen(name);
    const rows = options.map((train) => {
      const gone = Date.parse(train.expectedDeparture) < api.now();
      const row = el("tr");
      const radio = Object.assign(el("input"), {
        type: "radio", name, value: train.trainId, required: true,
        checked: !gone && train.trainId === previous, disabled: gone,
      });
      radio.setAttribute("aria-label", `${train.trainId} ${where(train)} ${clock(train[time])}`);
      const status = gone ? el("span", "Departed", "cxl")
        : delayCell(train[time === "expectedArrival" ? "scheduledArrival" : "scheduledDeparture"], train[time]);
      const pick = el("td"); pick.append(radio);
      const exp = el("td"); exp.append(status);
      row.append(
        pick,
        el("td", clock(train[time === "expectedArrival" ? "scheduledArrival" : "scheduledDeparture"]), "t"),
        exp,
        el("td", train.trainId, "id"),
        el("td", where(train)),
        el("td", train.platform),
      );
      row.classList.toggle("gone", gone);
      row.classList.toggle("sel", radio.checked);
      return row;
    });
    if (!rows.length) {
      const row = el("tr", null, "empty");
      const cell = el("td", emptyText);
      cell.colSpan = 6;
      row.append(cell);
      rows.push(row);
    }
    tbody.replaceChildren(...rows);
  }

  function renderForm() {
    const station = $("station").value;
    const here = trains.filter((train) => train.station === station);
    $("arr-station").textContent = `at ${place(station)}`;
    $("dep-station").textContent = `from ${place(station)}`;
    renderBoard(
      $("first-trains"), "first",
      here.filter((train) => train.origin !== station),
      { time: "expectedArrival", where: (train) => place(train.origin) },
      "No arriving services at this station.",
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
      { time: "expectedDeparture", where: (train) => place(train.destination) },
      first ? "No connecting services after this arrival." : "Select an arriving service first.",
    );
  }

  function markSelected(tbody) {
    for (const row of tbody.rows) row.classList.toggle("sel", Boolean(row.querySelector("input:checked")));
  }

  // Clicking anywhere on a board row selects it.
  function boardClick(event) {
    const row = event.target.closest("tr");
    const radio = row?.querySelector("input[type=radio]");
    if (!radio || radio.disabled || event.target === radio) return;
    radio.checked = true;
    radio.focus();
    radio.dispatchEvent(new Event("change", { bubbles: true }));
  }

  async function openRegistration() {
    $("dashboard").hidden = true;
    $("mock-controls").hidden = true;
    $("register").hidden = false;
    document.title = "Fog Mode · Monitor a connection";
    try {
      trains = await api.listTrains();
      showProblem(trains.length ? "" : "Timetable is empty. Seed the timetable, then reload.");
    } catch (error) {
      showProblem(error.message);
      return;
    }
    const stations = [...new Set(trains.map((train) => train.station))];
    const previous = $("station").value;
    $("station").replaceChildren(...stations.map((name) =>
      Object.assign(el("option", place(name)), { value: name, selected: name === previous })));
    $("station").disabled = stations.length < 2;
    renderForm();
  }

  async function submitTrip(event) {
    event.preventDefault();
    const second = trains.find((train) =>
      train.trainId === chosen("second") && train.station === $("station").value);
    if (!chosen("first") || !second) {
      showProblem("Select an arriving service and a connecting service.");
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

  // ---- Monitoring -----------------------------------------------------------
  const updateAge = (train) =>
    train?.lastEventTime ? Math.max(0, (api.now() - Date.parse(train.lastEventTime)) / MINUTE) : null;

  // Mirrors spread() in src/risk/model.py, only to draw the width of the curve. P(miss) itself
  // always comes from the backend.
  const spread = (age, noUpdate) => (age == null ? noUpdate : Math.min(15, 2 + 0.25 * age));

  function summarise(trip, second) {
    if (trip.lifecycleStatus !== "ACTIVE") return "This trip is no longer being monitored.";
    if (trip.pMiss == null) return "Initial evaluation pending. This can take up to a minute.";
    const ready = clock(Date.parse(trip.firstTrainExpectedArrival) + trip.walkingTime * MINUTE);
    const plat = second?.platform ? `platform ${second.platform}` : "the platform";
    const gap = Math.round(trip.connectionMargin);
    const relation = gap > 0 ? `${gap} min before ${trip.secondTrainId} departs`
      : gap < 0 ? `${-gap} min after ${trip.secondTrainId} departs`
        : `as ${trip.secondTrainId} departs`;
    return `Expected at ${plat} at ${ready}, ${relation}.`;
  }

  function renderFigures(trip, first, second) {
    const evaluated = trip.pMiss != null;
    $("fig-p").textContent = evaluated ? percent(trip.pMiss) : "–";
    $("fig-margin").textContent = evaluated ? `${signed(trip.connectionMargin)} min` : "–";
    $("fig-margin").classList.toggle("neg", evaluated && trip.connectionMargin < -0.5);
    $("fig-walk").textContent = `${trip.walkingTime} min`;
    const ages = [updateAge(first), updateAge(second)].filter((age) => age != null);
    const age = ages.length ? Math.min(...ages) : null;
    $("fig-age").textContent = age == null ? "None" : age < 1 ? "<1 min" : `${Math.round(age)} min`;
    $("fig-age").title = age == null ? "No feed update yet: using the timetable" : "Age of the newest train update";
  }

  function leg(time, scheduled, where, what, platform) {
    const item = el("li", null, "leg");
    const t = el("span", clock(time), "time");
    if (scheduled && Math.round(minutesBetween(scheduled, time)) !== 0) t.append(el("s", clock(scheduled)));
    const plat = el("span", "Plat", "plat");
    plat.append(el("b", platform ?? "–"));
    item.append(t, el("span", where, "where"), plat);
    const info = el("span", null, "what");
    info.append(...what);
    item.append(info);
    return item;
  }

  function renderItinerary(trip, first, second) {
    const arrStatus = first ? delayCell(first.scheduledArrival, trip.firstTrainExpectedArrival) : el("span", "No data");
    const depStatus = second ? delayCell(second.scheduledDeparture, trip.secondTrainExpectedDeparture) : el("span", "No data");
    const transfer = el("li", null, "transfer");
    transfer.append(`Transfer at ${place(trip.connectionStation)}: ${trip.walkingTime} min required`);
    if (trip.pMiss != null) {
      transfer.append(", margin ");
      transfer.append(el("b", `${signed(trip.connectionMargin)} min`));
    }
    $("itinerary").replaceChildren(
      leg(trip.firstTrainExpectedArrival, first?.scheduledArrival,
        `Arrive ${place(trip.connectionStation)}`,
        [`${trip.firstTrainId} from ${place(first?.origin)} · `, arrStatus], first?.platform),
      transfer,
      leg(trip.secondTrainExpectedDeparture, second?.scheduledDeparture,
        `Depart ${place(trip.connectionStation)}`,
        [`${trip.secondTrainId} to ${place(trip.destination)} · `, depStatus], second?.platform),
    );
  }

  function renderChart() {
    if (!current?.trip) return;
    const { trip, first, second } = current;
    const arrival = Date.parse(trip.firstTrainExpectedArrival) / MINUTE;
    const departure = Date.parse(trip.secondTrainExpectedDeparture) / MINUTE;
    const ready = clock((arrival + trip.walkingTime) * MINUTE);
    const sd = Math.max(0.5, Math.hypot(
      spread(updateAge(first), 4), spread(updateAge(second), 0), trip.walkingTimeStdDev));
    window.renderFogChart($("chart"), {
      arrival, departure, walk: trip.walkingTime, sd,
      arriveLabel: `${trip.firstTrainId} arr ${clock(trip.firstTrainExpectedArrival)}`,
      readyLabel: `At platform ${ready}`,
      departLabel: `${trip.secondTrainId} dep ${clock(trip.secondTrainExpectedDeparture)}`,
      description: `Estimated arrival at the platform ${ready}. ` +
        `${trip.secondTrainId} departs ${clock(trip.secondTrainExpectedDeparture)}.`,
    });
    $("chart-caption").textContent =
      `Normal estimate, σ ≈ ${sd.toFixed(1)} min. Red area = P(miss). ` +
      "σ grows with time since the last feed update.";
  }

  function renderAlternative(trip) {
    const active = trip.lifecycleStatus === "ACTIVE";
    const option = trip.suggestedAlternative;
    $("alternative").hidden = !active || trip.state !== "LIKELY_MISSED";
    if (!option) {
      $("alternative").replaceChildren(el("strong", `No later service to ${place(trip.destination)} in the timetable.`));
      return;
    }
    const margin = option.marginMinutes != null ? ` · margin ${signed(option.marginMinutes)} min` : "";
    $("alternative").replaceChildren(
      el("strong", "Alternative connection"),
      el("span", option.trainId, "alt-train"),
      el("span", `dep ${clock(option.scheduledDeparture)} · Plat ${option.platform} · to ${place(option.destination)}${margin}`),
      el("p", "Not rebooked automatically. Seat availability not checked."),
    );
  }

  function renderDashboard() {
    const { trip, first, second } = current;
    const active = trip.lifecycleStatus === "ACTIVE";
    const title = !active ? ENDED[trip.lifecycleStatus] ?? "Not monitoring"
      : trip.pMiss == null ? "Evaluating" : STATES[trip.state];
    $("dashboard").dataset.state = trip.pMiss == null || !active ? "" : trip.state;

    const crumb = $("route");
    crumb.replaceChildren(
      `${place(first?.origin) || trip.firstTrainId}`, el("span", "→", "sep"),
      `${place(trip.destination)}`, el("span", "·", "sep"),
      `change at ${place(trip.connectionStation)}`, el("span", "·", "sep"),
      `${trip.firstTrainId} / ${trip.secondTrainId}`,
    );
    if ($("state").textContent !== title) $("state").textContent = title;
    $("summary").textContent = summarise(trip, second);
    document.title = `${title} · ${trip.firstTrainId} / ${trip.secondTrainId} · Fog Mode`;

    renderFigures(trip, first, second);
    renderAlternative(trip);
    renderItinerary(trip, first, second);

    $("trip-id").textContent = trip.tripId;
    $("lifecycle").textContent = active ? "Active" : ENDED[trip.lifecycleStatus] ?? trip.lifecycleStatus;
    $("checked").textContent = trip.lastEvaluatedAt ? `${clock(trip.lastEvaluatedAt)} UTC` : "Not yet";
    $("stop").hidden = !active;
    renderChart();
  }

  function recordChange(trip) {
    if (trip.pMiss == null || current.version === trip.stateVersion) return;
    const row = el("tr");
    row.append(
      el("td", clock(trip.lastEvaluatedAt)),
      el("td", STATES[trip.state]),
      el("td", percent(trip.pMiss)),
      el("td", `${signed(trip.connectionMargin)} min`),
    );
    $("history").prepend(row);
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
      showProblem(watching.trip ? `${error.message} Showing last known status; retrying.` : error.message);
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

  function tick() {
    $("utc-clock").textContent = new Date(api.now()).toISOString().slice(11, 19);
  }

  $("env").textContent = useMock ? "DEMO" : "LIVE API";
  $("env").className = `env ${useMock ? "mock" : "live"}`;
  $("env").title = useMock ? "Demo: train updates come from the simulator panel instead of the AWS backend."
    : `Connected to ${config.apiBaseUrl}`;
  if (useMock) {
    $("email-hint").textContent = "Alerts are sent by email through Amazon SNS.";
    $("email-note").textContent = "Sent by Amazon SNS when the backend is connected.";
  }
  $("station").addEventListener("change", renderForm);
  $("first-trains").addEventListener("change", () => { markSelected($("first-trains")); renderConnections(); });
  $("second-trains").addEventListener("change", () => markSelected($("second-trains")));
  $("first-trains").addEventListener("click", boardClick);
  $("second-trains").addEventListener("click", boardClick);
  $("trip-form").addEventListener("submit", submitTrip);
  $("stop").addEventListener("click", stopWatching);
  $("mock-controls").addEventListener("click", ({ target }) => {
    if (!current?.trip) return;
    if (target.dataset.delay) api.controls.reportDelay(current.trip.firstTrainId, Number(target.dataset.delay));
    else if (target.dataset.skip) api.controls.skipMinutes(Number(target.dataset.skip));
    else return;
    tick();
    refresh();
  });
  addEventListener("resize", renderChart);
  addEventListener("hashchange", route);
  tick();
  setInterval(tick, 1000);
  route();
})();
