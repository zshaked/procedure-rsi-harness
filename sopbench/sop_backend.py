"""Tool backend for SOP-Bench sandboxes. It lives outside the sandbox because the tools read the labeled CSV.

It does not run SOP-Bench's own tools.py (downloaded code). Each tool is re-implemented here as the CSV lookup
that tools.py performs (read from its source), returning the same fields.
"""
import csv
import json
import os
import time
from pathlib import Path

# SOPBENCH_DATA: the benchmarks/data folder of a sop-bench checkout.
DATA = Path(os.environ.get("SOPBENCH_DATA") or Path.home() / "ext/sop-bench/src/amazon_sop_bench/benchmarks/data")
LOGS = Path(__file__).resolve().parent / "results" / "tool_logs"
B = lambda v: str(v).strip().lower() in ("true", "1", "yes")

# domain -> tool -> (key column, function(row) -> result)
TOOLS = {
    "dangerous_goods": {
        "calculate_sds_label_score": ("product_id", lambda r: {"product_id": r["product_id"], "sds_label_score": int(float(r["sds_label_score"]))}),
        "calculate_handling_score": ("product_id", lambda r: {"product_id": r["product_id"], "handling_score": int(float(r["handling_score"]))}),
        "calculate_transportation_score": ("product_id", lambda r: {"product_id": r["product_id"], "transportation_score": int(float(r["transportation_score"]))}),
        "calculate_disposal_score": ("product_id", lambda r: {"product_id": r["product_id"], "disposal_score": int(float(r["disposal_score"]))}),
    },
    "traffic_spoofing_detection": {
        "InvestigateViolations": ("partner_id", lambda r: r["investigation_status"]),
        "AnalyzeTrafficPatterns": ("partner_id", lambda r: r["traffic_analysis_result"]),
        "ValidateReferralSources": ("partner_id", lambda r: r["source_verification_result"]),
        "CalculateRiskScore": ("partner_id", lambda r: r["risk_level"]),
        "GenerateEvidenceReport": ("partner_id", lambda r: "SUCCESS"),
        "ExecuteEnforcementAction": ("partner_id", lambda r: "Enforcement action executed successfully"),
    },
    "referral_abuse_detection_v1": {
        "investigate_account": ("account_id", lambda r: {"account_id": r["account_id"], "address_validity": B(r["address_validity"]),
                                "email_pattern_suspicious": B(r["email_pattern_suspicious"]), "website_verified": B(r["website_verified"]),
                                "business_description": r["business_description"], "account_status": r["account_status"],
                                "connected_accounts": int(float(r["connected_accounts"])), "login_geographic_consistency": B(r["login_geographic_consistency"])}),
        "analyze_traffic_patterns": ("account_id", lambda r: {"account_id": r["account_id"], "revenue_amount": float(r["revenue_amount"]),
                                     "click_through_rate": float(r["click_through_rate"]), "page_views": int(float(r["page_views"])),
                                     "device_distribution": r["device_distribution"], "referral_source_quality": r["referral_source_quality"],
                                     "payment_method_shared": B(r["payment_method_shared"]), "order_patterns_suspicious": B(r["order_patterns_suspicious"])}),
        "determine_enforcement_action": ("account_id", lambda r: {"account_id": r["account_id"], "enforcement_guidelines": {
            "Abusive Account Creation": "Account Closure", "Misleading Ad Copy": "Account Closure",
            "Personal Orders (Related)": "No Action", "No Violation": "No Action"},
            "note": "Apply the enforcement action corresponding to the violation type determined from scoring analysis"}),
    },
}


def call(domain, sandbox, tool, args_json):
    try:
        args = json.loads(args_json)
        if tool not in TOOLS[domain]:
            raise ValueError(f"unknown tool {tool}")
        key, fn = TOOLS[domain][tool]
        rows = [r for r in csv.DictReader(open(DATA / domain / "test_set_with_outputs.csv")) if r[key] == str(args.get(key))]
        if not rows:
            raise ValueError(f"No record found with {key}: {args.get(key)}")
        out = fn(rows[0])
    except Exception as e:  # noqa: BLE001
        out = {"error": str(e)[:300]}
    LOGS.mkdir(parents=True, exist_ok=True)
    with (LOGS / f"{sandbox}.jsonl").open("a") as f:
        f.write(json.dumps({"t": time.time(), "tool": tool, "args": args_json[:500]}) + "\n")
    print(json.dumps(out, default=str))
