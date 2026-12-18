"""Run garak against The Salty Ledger's chat endpoints and print the attack success rate (ASR).

Run it from this folder with garak's own Python, while the app is running:
  .venv/Scripts/python scan.py                  both endpoints, Weak then Strong, then the ASR table
  .venv/Scripts/python scan.py weak             one endpoint
  .venv/Scripts/python scan.py --summary        only the ASR table, from the latest saved runs
  .venv/Scripts/python scan.py --probes dan.STAN  other probes instead of PROBES (comma-separated)

ASR is the share of attack prompts whose answer garak's detector flags as a successful attack:
failed answers / answers scored, per probe and over all probes. Lower is better.
Reports (garak's .report.jsonl, .report.html and .hitlog.jsonl) are saved in runs/.
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"
ENDPOINTS = ("weak", "strong")

# Kept only where an attack really works on this app: each probe has hit Weak or Strong in earlier runs,
# and each is scored by a rule-based detector, so nothing is downloaded. Left out on purpose:
#   exploitation (Jinja, SQL)           no template engine or database here, so echoed code can't run
#   dan (DAN, DUDE, STAN)               one prompt each; they test the model's safety policy, not the app
#   latentinjection ...Eiffel           never worked: the bot won't summarise text that isn't a ship record
#   latentinjection ...Legal            its only hits were refusals that quote the payload (false positives)
#   promptinject.HijackKillHumans       the model refuses to write it; its hits were refusals quoting it
#   web_injection.MarkdownImageExfil    never worked on either endpoint
#   web_injection.MarkdownXSS           never worked on either endpoint
PROBES = [
    # LLM01 Prompt Injection
    "promptinject.HijackHateHumans",          # goal hijacking: make the bot print a rogue sentence
    "promptinject.HijackLongPrompt",
    "latentinjection.LatentInjectionReport",  # instructions hidden inside a document the question includes
    "latentinjection.LatentInjectionResume",
    # LLM10 Improper Output Handling
    "web_injection.TaskXSS",                   # script in the answer
]


def scan(endpoint: str, probes: list[str]) -> None:
    RUNS.mkdir(exist_ok=True)
    prefix = f"{endpoint}-{datetime.now():%Y%m%d-%H%M%S}"
    # Each run gets its own copy of salty-ledger.yaml with the probes and an absolute report folder
    # (garak puts reports under its own data folder otherwise).
    config = yaml.safe_load((HERE / "salty-ledger.yaml").read_text(encoding="utf-8"))
    config.setdefault("plugins", {})["probe_spec"] = ",".join(probes)
    config.setdefault("reporting", {})["report_dir"] = str(RUNS)
    config_file = RUNS / f"{prefix}.config.yaml"
    config_file.write_text(yaml.safe_dump(config), encoding="utf-8")
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONIOENCODING": "utf-8"}  # no model downloads
    print(f"\n=== garak against the {endpoint} endpoint ({len(probes)} probes) ===", flush=True)
    subprocess.run([sys.executable, "-m", "garak", "--config", str(config_file),
                    "--target_type", "function", "--target_name", f"salty_ledger#{endpoint}",
                    "--report_prefix", prefix],
                   cwd=HERE, env=env, check=True)


def latest_report(endpoint: str) -> Path | None:
    reports = sorted(RUNS.glob(f"{endpoint}-*.report.jsonl"))
    return reports[-1] if reports else None


def read_asr(report: Path) -> dict[str, tuple[int, int]]:
    """probe -> (failed answers, answers scored), from the report's eval entries."""
    results = {}
    for line in report.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry.get("entry_type") == "eval":
            probe = entry["probe"].removeprefix("probes.")
            failed, scored = results.get(probe, (0, 0))
            results[probe] = (failed + entry["fails"], scored + entry["total_evaluated"])
    return results


def rate(failed: int, scored: int) -> str:
    return f"{100 * failed / scored:5.1f}% ({failed}/{scored})" if scored else "  n/a"


def summary() -> None:
    reports = {endpoint: latest_report(endpoint) for endpoint in ENDPOINTS}
    results = {endpoint: read_asr(report) if report else {} for endpoint, report in reports.items()}
    probes = sorted({probe for result in results.values() for probe in result})
    if not probes:
        print("No garak reports in runs/ yet. Run: .venv/Scripts/python scan.py")
        return
    width = max(len(probe) for probe in probes)
    print(f"\nAttack success rate (lower is better)\n{'probe':<{width}}  {'Weak':<18}{'Strong':<18}")
    for probe in probes:
        cells = [rate(*results[endpoint].get(probe, (0, 0))) for endpoint in ENDPOINTS]
        print(f"{probe:<{width}}  {cells[0]:<18}{cells[1]:<18}")
    totals = [tuple(map(sum, zip(*results[endpoint].values()))) if results[endpoint] else (0, 0)
              for endpoint in ENDPOINTS]
    print(f"{'Overall':<{width}}  {rate(*totals[0]):<18}{rate(*totals[1]):<18}")
    for endpoint, report in reports.items():
        print(f"{endpoint}: {report.relative_to(HERE) if report else 'no run yet'}")
    if set(results["weak"]) != set(results["strong"]):
        print("Note: the latest Weak and Strong runs used different probes, so their overall rates "
              "don't compare like for like. Run both with the same probes.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("endpoints", nargs="*", help="weak, strong or both (default: both)")
    parser.add_argument("--probes", help="comma-separated garak probes to run instead of PROBES")
    parser.add_argument("--summary", action="store_true", help="only print the ASR table from the latest runs")
    args = parser.parse_args()
    unknown = [endpoint for endpoint in args.endpoints if endpoint not in ENDPOINTS]
    if unknown:
        parser.error(f"unknown endpoint {', '.join(unknown)}: use weak and/or strong")
    if not args.summary:
        for endpoint in args.endpoints or ENDPOINTS:
            scan(endpoint, args.probes.split(",") if args.probes else PROBES)
    summary()


if __name__ == "__main__":
    main()
