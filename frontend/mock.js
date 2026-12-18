// Mock backend for demos without AWS. It has the same methods as api.js and returns the same
// shapes, plus `controls` for changing the story. Nothing here is used with the real API.
window.createMockApi = function createMockApi() {
  const MINUTE = 60_000;
  const start = Math.floor(Date.now() / MINUTE) * MINUTE;
  let skipped = 0;
  const now = () => Date.now() + skipped;
  const iso = (ms) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");

  // [id, origin, destination, arrives in, departs in, platform] relative to page load.
  const trains = [
    ["T101", "WESTPORT", "CENTRAL", 30, 35, "2"],
    ["T103", "RIVERBEND", "CENTRAL", 48, 53, "1"],
    ["T102", "CENTRAL", "NORTHGATE", 45, 50, "4"],
    ["T112", "CENTRAL", "EASTBAY", 55, 60, "6"],
    ["T104", "CENTRAL", "NORTHGATE", 75, 80, "4"],
    ["T114", "CENTRAL", "EASTBAY", 90, 95, "6"],
    ["T106", "CENTRAL", "NORTHGATE", 130, 135, "5"],
  ].map(([trainId, origin, destination, arrives, departs, platform]) => {
    const scheduledArrival = iso(start + arrives * MINUTE);
    const scheduledDeparture = iso(start + departs * MINUTE);
    return {
      trainId, station: "CENTRAL", origin, destination, platform,
      scheduledArrival, scheduledDeparture,
      serviceDate: scheduledDeparture.slice(0, 10),
      expectedArrival: scheduledArrival,
      expectedDeparture: scheduledDeparture,
      lastEventTime: null,
    };
  });
  const find = (id) => trains.find((train) => train.trainId === id);
  const trips = new Map();

  // JavaScript copy of src/risk, for mock mode only.
  const spread = (age) => Math.min(15, 2 + 0.25 * Math.max(0, age));
  function normalBelowZero(mean, sd) {
    if (sd === 0) return mean < 0 ? 1 : 0;
    const z = Math.abs(mean) / sd;
    const t = 1 / (1 + 0.2316419 * z);
    const tail = (Math.exp((-z * z) / 2) / Math.sqrt(2 * Math.PI)) * t *
      (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
    return mean >= 0 ? tail : 1 - tail;
  }
  function nextState(current, p) {
    if (p > 0.8 || (current === "LIKELY_MISSED" && p >= 0.7)) return "LIKELY_MISSED";
    if (p > 0.3 || (current !== "ON_TRACK" && p >= 0.2)) return "AT_RISK";
    return "ON_TRACK";
  }

  function evaluate(trip) {
    const first = find(trip.firstTrainId);
    const second = find(trip.secondTrainId);
    const arrival = Date.parse(first.expectedArrival);
    const departure = Date.parse(second.expectedDeparture);
    if (trip.lifecycleStatus !== "ACTIVE" || now() >= departure) return;
    const age = (train) => (now() - Date.parse(train.lastEventTime)) / MINUTE;
    const margin = (departure - arrival) / MINUTE - trip.walkingTime;
    const sd = Math.hypot(
      first.lastEventTime ? spread(age(first)) : 4,
      second.lastEventTime ? spread(age(second)) : 0,
      trip.walkingTimeStdDev,
    );
    const pMiss = normalBelowZero(margin, sd);
    const state = nextState(trip.state, pMiss);
    const ready = arrival + trip.walkingTime * MINUTE;
    const option = state !== "LIKELY_MISSED" ? null : trains
      .filter((train) => train.destination === trip.destination && train.trainId !== trip.secondTrainId)
      .filter((train) => Date.parse(train.scheduledDeparture) > Math.max(ready, now()))
      .sort((a, b) => a.scheduledDeparture.localeCompare(b.scheduledDeparture))[0];
    Object.assign(trip, {
      pMiss, connectionMargin: margin,
      stateVersion: trip.stateVersion + (state !== trip.state ? 1 : 0),
      state,
      rerouted: Boolean(option),
      suggestedAlternative: option ? {
        trainId: option.trainId,
        scheduledDeparture: option.scheduledDeparture,
        platform: option.platform,
        destination: option.destination,
        marginMinutes: (Date.parse(option.scheduledDeparture) - ready) / MINUTE,
      } : null,
      lastEvaluatedAt: iso(now()),
    });
  }

  function requireTrip(id) {
    const trip = trips.get(id);
    if (!trip) throw new Error("This mock trip no longer exists. Mock trips are lost when the page reloads.");
    return trip;
  }

  return {
    now,
    listTrains: async () => structuredClone(trains),
    createTrip: async (request) => {
      const trip = {
        tripId: crypto.randomUUID?.() ?? `mock-${Date.now()}`,
        firstTrainId: request.firstTrainId,
        secondTrainId: request.secondTrainId,
        connectionStation: request.connectionStation,
        destination: request.destination,
        walkingTime: request.walkingTime,
        walkingTimeStdDev: 2,
        state: "ON_TRACK", stateVersion: 1, lifecycleStatus: "ACTIVE",
        pMiss: null, connectionMargin: null, rerouted: false, suggestedAlternative: null,
        createdAt: iso(now()),
        expiresAt: iso(Date.parse(find(request.secondTrainId).scheduledDeparture) + 60 * MINUTE),
        lastEvaluatedAt: null,
      };
      trips.set(trip.tripId, trip);
      return { tripId: trip.tripId, state: trip.state, lifecycleStatus: trip.lifecycleStatus };
    },
    getTrip: async (id) => {
      const trip = requireTrip(id);
      evaluate(trip);
      return structuredClone({
        ...trip,
        firstTrainExpectedArrival: find(trip.firstTrainId).expectedArrival,
        secondTrainExpectedDeparture: find(trip.secondTrainId).expectedDeparture,
        lastUpdatedAt: trip.lastEvaluatedAt,
      });
    },
    stopTrip: async (id) => {
      requireTrip(id).lifecycleStatus = "STOPPED";
      return { tripId: id, lifecycleStatus: "STOPPED" };
    },
    controls: {
      reportDelay(trainId, minutes) {
        const train = find(trainId);
        train.expectedArrival = iso(Date.parse(train.scheduledArrival) + minutes * MINUTE);
        train.expectedDeparture = iso(Date.parse(train.scheduledDeparture) + minutes * MINUTE);
        train.lastEventTime = iso(now());
      },
      skipMinutes(minutes) {
        skipped += minutes * MINUTE;
      },
    },
  };
};
