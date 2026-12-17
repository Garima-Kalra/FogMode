"""Run the evaluation and write JSON and CSV results.

    python -m evaluation.run
    python -m evaluation.run --dutch-data ~/Downloads/services-2026-11.csv.gz

Real delay data: Rijden de Treinen (https://www.rijdendetreinen.nl/en/open-data), CC BY 4.0.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from evaluation.journeys import from_dutch_archive, simulate  # noqa: E402
from evaluation.metrics import evaluate  # noqa: E402


def _percent(value: float | None) -> str:
    return "-" if value is None else f"{value:.1%}"


def _print(name: str, result: dict) -> None:
    print(f"\n{name}: {result['journeys']} journeys, {result['missed']} missed")
    print(f"{'':28}{'recall':>8}{'>=5 min':>9}{'false al.':>10}{'precis.':>9}{'lead':>7}{'changes':>9}")
    for policy, s in result["policies"].items():
        print(
            f"{policy:28}{_percent(s['recall']):>8}{_percent(s['recall_5min_lead']):>9}"
            f"{_percent(s['false_alarm_rate']):>10}{_percent(s['precision']):>9}"
            f"{s['median_lead_min'] or '-':>7}{s['warning_changes_per_100']:>9}"
        )
    c = result["calibration"]
    print(f"Brier {c['brier_model']} (always guessing the base rate: {c['brier_always_base_rate']})")
    for b in c["buckets"]:
        print(
            f"  P(miss) {b['range']}: predicted {b['mean_predicted']:.3f}, "
            f"actual {b['actually_missed']:.3f}  (n={b['journeys']})"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--journeys", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--dutch-data", type=Path, help="services-YYYY-MM.csv.gz")
    parser.add_argument("--dutch-journeys", type=int, default=20000)
    parser.add_argument("--dutch-from", default="2026-11-02")
    parser.add_argument("--dutch-to", default="2026-11-08")
    parser.add_argument("--out", type=Path, default=ROOT / "evaluation" / "results")
    args = parser.parse_args()

    results = {"simulated": evaluate(simulate(args.journeys, args.seed))}
    if args.dutch_data:
        results["dutch_real_delays"] = evaluate(
            from_dutch_archive(
                args.dutch_data.expanduser(),
                args.dutch_journeys,
                args.seed,
                args.dutch_from,
                args.dutch_to,
            )
        )

    args.out.mkdir(parents=True, exist_ok=True)
    settings = {k: v for k, v in vars(args).items() if k not in ("out", "dutch_data")}
    (args.out / "results.json").write_text(
        json.dumps({"settings": settings, **results}, indent=2) + "\n"
    )
    with (args.out / "results.csv").open("w", newline="") as file:
        writer = None
        for dataset, result in results.items():
            _print(dataset, result)
            for policy, scores in result["policies"].items():
                row = {"dataset": dataset, "policy": policy, **scores}
                if writer is None:
                    writer = csv.DictWriter(file, fieldnames=list(row))
                    writer.writeheader()
                writer.writerow(row)


if __name__ == "__main__":
    main()
