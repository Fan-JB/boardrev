"""JSON command line interface for the offline studio."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path

from .gates import BomCostGate, DfmGate, ErcDrcGate, PowerBudgetGate
from .models import BomItem, BomPart, BomPlan, EvidencePack, GateResult, GateStatus, ProductContract
from .reviewer import contract_snapshot, render_markdown, render_review, review

DEFAULT_REPORT_DIR = Path(r"D:\AI-Team-OS\runs\COMP-001\W3B")
REPORT_FILES = ("evidence-pack.json", "evidence-pack.md")


def read_json(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JSON input must be an object")
    return data


def load_contract(path):
    data = read_json(path)
    proposal = data.pop("bom_proposal", None)
    return ProductContract(**data), proposal


def load_bom(data):
    evidence_fields = {"price_status", "price_source", "parts", "external_item"}
    items = tuple(BomItem(
        **{key: value for key, value in item.items() if key not in evidence_fields},
        parts=tuple(BomPart(part["ref"], part.get("hand_solderable"))
                    for part in item.get("parts", ())),
    ) for item in data["items"])
    return BomPlan(**(data | {"items": items}))


def load_evidence(path):
    data = read_json(path)
    results = tuple(
        GateResult(**(result | {"status": GateStatus(result["status"])}))
        for result in data["results"]
    )
    return EvidencePack(data["product"], results)


def render_evidence(pack):
    return asdict(pack) | {"status": pack.status}


def write_json(path, payload):
    contents = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    path.write_text(contents + "\n", encoding="utf-8")


def build_review(evidence_path, contract_path):
    pack = load_evidence(evidence_path)
    digest, summary = contract_snapshot(contract_path)
    return render_review(review(pack, contract_sha256=digest, contract_summary=summary))


def run(args):
    if args.command == "review":
        return build_review(args.evidence, args.contract)

    pack = load_evidence(args.evidence)
    digest, summary = contract_snapshot(args.contract)
    report = review(pack, contract_sha256=digest, contract_summary=summary)

    target = args.out_dir
    paths = tuple(target / name for name in REPORT_FILES)
    for path in paths:
        if path.exists():
            raise ValueError(f"refusing to overwrite existing file: {path}")
    target.mkdir(parents=True, exist_ok=True)
    write_json(paths[0], render_review(report))
    paths[1].write_text(render_markdown(report, args.evidence.name), encoding="utf-8")
    for path in paths:
        print(f"wrote {path}")


def run_stage(args):
    contract, proposal = load_contract(args.contract)
    if args.command == "plan":
        return {
            "contract": asdict(contract),
            "stages": ["architecture", "bom_cost", "eda", "verification", "manufacturing_package"],
        }
    if args.command == "bom":
        if proposal is None:
            raise ValueError("contract needs bom_proposal with candidate items")
        return asdict(load_bom(proposal))

    bom = load_bom(read_json(args.bom))
    gates = (ErcDrcGate(native_erc=args.native_erc), BomCostGate(), PowerBudgetGate(), DfmGate())
    return render_evidence(EvidencePack(contract.name, tuple(gate.evaluate(contract, bom) for gate in gates)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("plan", "bom", "gate"):
        subparser = commands.add_parser(command)
        subparser.add_argument("--out", type=Path, required=True)
        subparser.add_argument("--contract", type=Path, required=True)
        if command == "gate":
            subparser.add_argument("--bom", type=Path, required=True)
            subparser.add_argument("--native-erc", type=Path,
                                   help="Raw JLCEDA invoke JSON containing strict schematic ERC results")
    review_parser = commands.add_parser("review")
    review_parser.add_argument("--contract", type=Path, required=True)
    review_parser.add_argument("--evidence", type=Path, required=True)
    review_parser.add_argument("--out", type=Path, required=True)
    report_parser = commands.add_parser("report")
    report_parser.add_argument("--contract", type=Path, required=True)
    report_parser.add_argument("--evidence", type=Path, required=True)
    report_parser.add_argument("--out-dir", type=Path, default=DEFAULT_REPORT_DIR)
    args = parser.parse_args(argv)
    try:
        if args.command == "report":
            run(args)
            return
        inputs = (getattr(args, name, None) for name in ("contract", "bom", "evidence", "native_erc"))
        for source in inputs:
            if source is not None and (
                source.resolve() == args.out.resolve()
                or (args.out.exists() and source.exists() and args.out.samefile(source))
            ):
                raise ValueError("output path must differ from each input path")
        payload = run(args) if args.command == "review" else run_stage(args)
        write_json(args.out, payload)
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
