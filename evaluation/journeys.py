"""Journeys with known outcomes: simulated, or built from real Dutch train delays.

Outcomes never come from the risk model. The simulator deliberately uses skewed,
heavy-tailed delays, NOT the normal distribution that the model assumes.

All times are in minutes on one clock per journey.
"""

from __future__ import annotations

import csv
import gzip
import random
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

WALK_MEAN = 5.0


@dataclass(frozen=True)
class Update:
    time: float
    expected: float  # arrival for the first train, departure for the second


@dataclass(frozen=True)
class Journey:
    scheduled_arrival: float
    scheduled_departure: float
    actual_arrival: float
    actual_departure: float
    actual_walk: float
    first_updates: list[Update] = field(default_factory=list)
    second_updates: list[Update] = field(default_factory=list)

    @property
    def missed(self) -> bool:
        return self.actual_arrival + self.actual_walk > self.actual_departure


def _random_walk_time(rng: random.Random) -> float:
    """Right-skewed walking time: mean about 5 min, SD about 2 min, never negative."""
    return rng.gammavariate(6.25, WALK_MEAN / 6.25)


def _delay_path(rng: random.Random, steps: int, disruption_chance: float) -> list[float]:
    """True delay at each 5-minute step: small drift plus occasional sudden disruptions."""
    delay = rng.expovariate(1 / 1.5)
    path = []
    for _ in range(steps):
        delay += rng.gauss(0, 0.8)
        if rng.random() < disruption_chance:
            delay += 3 + rng.paretovariate(1.5) * 3
        delay = min(max(delay, 0.0), 120.0)
        path.append(delay)
    return path


def _reported(
    rng: random.Random, path: list[float], start: float, scheduled: float, end: float
) -> list[Update]:
    """What the feed shows: the delay so far, with lost messages and some total outages."""
    silent_from = rng.uniform(start, end) if rng.random() < 0.15 else float("inf")
    updates = []
    for step, delay in enumerate(path):
        time = start + 5 * step
        if time < min(silent_from, end) and rng.random() > 0.15:
            updates.append(Update(time, scheduled + round(delay)))
    return updates


def simulate(count: int, seed: int) -> list[Journey]:
    rng = random.Random(seed)
    journeys = []
    for _ in range(count):
        arrival, departure = 60.0, 60.0 + rng.uniform(7, 25)
        first_path = _delay_path(rng, 13, 0.05)
        second_path = _delay_path(rng, 13, 0.01)
        actual_arrival = arrival + first_path[-1]
        actual_departure = departure + second_path[-1]
        journeys.append(
            Journey(
                scheduled_arrival=arrival,
                scheduled_departure=departure,
                actual_arrival=actual_arrival,
                actual_departure=actual_departure,
                actual_walk=_random_walk_time(rng),
                first_updates=_reported(rng, first_path, 0.0, arrival, actual_arrival),
                second_updates=_reported(
                    rng, second_path, departure - 60, departure, actual_departure
                ),
            )
        )
    return journeys


@dataclass(frozen=True)
class _Stop:
    station: str
    arrival: float | None
    arrival_delay: float
    departure: float | None
    departure_delay: float


def _to_minutes(timestamp: str) -> float | None:
    return datetime.fromisoformat(timestamp).timestamp() / 60 if timestamp else None


def _load_services(path: Path, first_date: str, last_date: str) -> list[list[_Stop]]:
    """Read services in a date range, skipping any with a cancelled stop."""
    services: dict[str, list[_Stop]] = defaultdict(list)
    cancelled = set()
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            if not first_date <= row["Service:Date"] <= last_date:
                continue
            service = row["Service:RDT-ID"]
            if "true" in (row["Stop:Arrival cancelled"], row["Stop:Departure cancelled"]):
                cancelled.add(service)
            services[service].append(
                _Stop(
                    station=row["Stop:Station code"],
                    arrival=_to_minutes(row["Stop:Arrival time"]),
                    arrival_delay=float(row["Stop:Arrival delay"] or 0),
                    departure=_to_minutes(row["Stop:Departure time"]),
                    departure_delay=float(row["Stop:Departure delay"] or 0),
                )
            )
    return [stops for service, stops in services.items() if service not in cancelled]


def _earlier_updates(stops: list[_Stop], index: int, scheduled: float) -> list[Update]:
    """Replay the delay seen at each earlier stop as a live update at that moment."""
    updates = []
    for stop in stops[:index]:
        if stop.departure is not None:
            time = stop.departure + stop.departure_delay
            updates.append(Update(time, scheduled + stop.departure_delay))
    return sorted(updates, key=lambda update: update.time)


def from_dutch_archive(
    path: Path, count: int, seed: int, first_date: str, last_date: str
) -> list[Journey]:
    """Pair real trains at a shared station with 7-25 minutes between them.

    Delays are real. The pairs are random (not real passengers' trips), and walking times
    are simulated, because the archive does not contain them.
    """
    rng = random.Random(seed)
    services = _load_services(path, first_date, last_date)

    departures: dict[str, list[tuple[float, int, int]]] = defaultdict(list)
    arrivals = []
    for service_index, stops in enumerate(services):
        for stop_index, stop in enumerate(stops):
            if stop.departure is not None:
                departures[stop.station].append((stop.departure, service_index, stop_index))
            if stop.arrival is not None and stop_index >= 3:
                arrivals.append((service_index, stop_index))
    for rows in departures.values():
        rows.sort()

    journeys: list[Journey] = []
    rng.shuffle(arrivals)
    for service_index, stop_index in arrivals:
        if len(journeys) == count:
            break
        stop = services[service_index][stop_index]
        rows = departures[stop.station]
        low = bisect_left(rows, (stop.arrival + 7, -1, -1))
        high = bisect_left(rows, (stop.arrival + 25, -1, -1))
        options = [row for row in rows[low:high] if row[1] != service_index]
        if not options:
            continue
        departure, second_service, second_index = rng.choice(options)
        second_stop = services[second_service][second_index]
        journeys.append(
            Journey(
                scheduled_arrival=stop.arrival,
                scheduled_departure=departure,
                actual_arrival=stop.arrival + stop.arrival_delay,
                actual_departure=departure + second_stop.departure_delay,
                actual_walk=_random_walk_time(rng),
                first_updates=_earlier_updates(services[service_index], stop_index, stop.arrival),
                second_updates=_earlier_updates(services[second_service], second_index, departure),
            )
        )
    return journeys
