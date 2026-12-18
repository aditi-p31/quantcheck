#!/usr/bin/env python3
"""Compare saved Ollama model-layer IDs with seven historical QuantCheck records.

Offline only. No code, evaluation or network access is needed from the model.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parents[1] / "examples" / "digests"
REVISION = "63c97d8da3df7e691f41b987fe60928414e68a9c"
BASE = "https://github.com/aditi-p31/quantcheck/blob/" + REVISION + "/rerun-2026-10/serial/"
SOURCES = {
    "census_digests.json": "210dfbe1fc7a627f47c0a3720c662a341ea34d98d0fa1d4cf7908c49bbd003b4",
    "numbers_regroup.json": "a763103470d7f29aa86334b4b15b1f9b3c9e82e2c0063b39a512234462b72382",
}
MODEL = "application/vnd.ollama.image.model"
FIXTURE_HASH = "28d0ab5c42384ca25b98b155742c9c07817d645f373febf307997ab723334861"


def unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key: " + key)
        obj[key] = value
    return obj


def read(path, expected=None):
    raw = path.read_bytes()
    if expected and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("file differs from pinned bytes: " + path.name)
    result = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(result, dict):
        raise ValueError("expected a JSON object")
    return result


def derive(directory):
    files = {name: read(directory / name, h) for name, h in SOURCES.items()}
    meta = files["census_digests.json"]
    rows = []
    for sample in files["numbers_regroup.json"]["suspects"]:
        row = meta["artifacts"][sample["tag"]]
        if row["channel"] != "ollama-official":
            raise ValueError("unexpected channel")
        rows.append({"tag": sample["tag"], "model_digest": "sha256:" + row["blob_sha256"],
                     "historical_solved_of_15": sample["smoke_rescored"],
                     "historical_solved_of_164": sample["full164"]})
    return {
        "schema_version": 1, "source_revision": REVISION,
        "data_attribution": "Aditi Patodiya (2026), Broken on Arrival, https://arxiv.org/abs/2609.05881v3",
        "license": "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)",
        "transformation": "Joined suspects to artifacts by tag. Selected model-layer SHA-256 and two HumanEval+ counts.",
        "sources": [{"url": BASE + n, "sha256": h} for n, h in SOURCES.items()],
        "census_date": "2026-08-12", "runtime": meta["server"],
        "scope": "Historical suspects only. No current performance, authenticity or corruption verdict.",
        "rows": rows,
    }


def model_digest(manifest):
    layers = manifest.get("layers")
    if not isinstance(layers, list) or any(not isinstance(x, dict) for x in layers):
        raise ValueError("expected layers array of objects")
    models = [x for x in layers if x.get("mediaType") == MODEL]
    if len(models) != 1:
        raise ValueError("expected exactly one Ollama model layer")
    return models[0].get("digest")


def compare(observed, fixture):
    if not observed:
        raise ValueError("no observations")
    known = {r["tag"]: r["model_digest"] for r in fixture["rows"]}
    reverse = {v: k for k, v in known.items()}
    rows = []
    for tag, digest in sorted(observed.items()):
        if not isinstance(tag, str) or not tag.strip() or tag != tag.strip():
            raise ValueError("invalid tag")
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError("expected lowercase sha256: and 64 hex digits for " + tag)
        status = ("outside_fixture" if tag not in known else
                  "same_model_digest" if known[tag] == digest else "model_digest_changed")
        rows.append({"tag": tag, "observed_model_digest": digest,
                     "expected_model_digest": known.get(tag), "tag_comparison": status,
                     "historical_tag_for_observed_digest": reverse.get(digest)})
    return {"reference_revision": REVISION, "functional_status": "not_evaluated",
            "historical_runtime": fixture["runtime"], "historical_date": fixture["census_date"],
            "historical_template_sha256": None, "current_retest": "unknown",
            "observations": rows, "unobserved_fixture_tags": sorted(known.keys() - observed.keys())}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--snapshot", type=Path, help="JSON map from tag to model digest")
    group.add_argument("--manifest", type=Path, help="saved Ollama manifest, needs --tag")
    group.add_argument("--screen-dir", type=Path, help="verify a saved screen and compare its model digest")
    group.add_argument("--verify-sources", type=Path, help="directory containing both pinned source files")
    parser.add_argument("--tag", help="exact library tag corresponding to the manifest")
    args = parser.parse_args(argv)
    if (args.manifest is None) != (args.tag is None):
        parser.error("--manifest and --tag must be used together")
    try:
        fixture = read(HERE / "seven-tags.json", FIXTURE_HASH)
        if args.verify_sources:
            if derive(args.verify_sources) != fixture:
                raise ValueError("fixture differs from source join")
            print(json.dumps({"matched_rows": len(fixture["rows"]), "source_revision": REVISION}))
            return 0
        if args.screen_dir:
            import intoto
            screen = intoto.verify_run(args.screen_dir)
            record = read(args.screen_dir / "run_record.json")
            report = compare({record["tag"]: "sha256:" + screen["model_sha256"]}, fixture)
            report["recorded_screen"] = screen
        else:
            obs = read(args.snapshot) if args.snapshot else {args.tag: model_digest(read(args.manifest))}
            report = compare(obs, fixture)
        print(json.dumps(report, indent=2))
        return int(any(x["tag_comparison"] != "same_model_digest" for x in report["observations"]))
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError, RecursionError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
