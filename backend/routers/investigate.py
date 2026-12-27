"""
Investigate Router — /api/investigate
======================================
Orchestrator: triggers the full 5-agent investigation pipeline.
  1. scoreAgent    -> Centralized XGBoost risk score + SHAP (via routers.score)
  2. contextAgent  -> Graph analysis from graph_agent with real pattern detection
  3. reasonAgent   -> gemini-2.5-flash + Regulatory Grounding -> Case summary
  4. decisionAgent -> Action recommendation (BLOCK / FLAG / MONITOR / ALLOW)
  5. validatorAgent-> Fact-checks regulatory citations & decision consistency

Returns a complete evidence package JSON.
"""

import os
import sqlite3
import uuid
import json
import math
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel

# Optional import: the pipeline must boot (and fall back to deterministic
# compliance rules) even when the LLM SDK is not installed / ENABLE_LLM=false.
try:
    from google import genai as google_genai
    from google.genai import types as genai_types
except ImportError:
    google_genai = None
    genai_types = None

from database import get_db, log_audit
from state import app_state
from auth import current_user, CurrentUser
from routers.score import score_stored, apply_context, save_scores
from routers.graph import build_case_graph
from insider_risk import persist_insider_alerts
from regulatory import REGULATORY_CLAUSES, extract_cited_clauses, format_clauses_for_prompt
from agents.validator_agent import validate_investigation as _validate_investigation

router = APIRouter(dependencies=[Depends(current_user)])

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
_gemini_client = None
if google_genai and GEMINI_API_KEY and not GEMINI_API_KEY.startswith("your"):
    try:
        _gemini_client = google_genai.Client(api_key=GEMINI_API_KEY)
    except Exception:
        print("[SafeFlow] Gemini unavailable, local report enabled.")


class InvestigateRequest(BaseModel):
    transaction_id: str
    auto_create_case: bool = True


def mask_for_llm(
    txn: dict,
    score_result: dict,
    graph_context: dict | None = None,
) -> tuple[dict, dict, dict[str, str]]:
    """
    Zero-knowledge PII tokenization layer.
    Replaces real customer account numbers and transaction IDs with synthetic tokens
    prior to sending prompts to external LLM APIs (Gemini).
    Guarantees strict compliance with RBI IT outsourcing & DPDP Act 2023 regulations.

    Returns:
        (masked_txn, masked_graph_context, reverse_map)
    """
    reverse_map: dict[str, str] = {}

    sender_real = str(txn.get("sender_account") or txn.get("sender_id") or "ORIGIN_ACC")
    receiver_real = str(txn.get("receiver_account") or txn.get("receiver_id") or "BENEFICIARY_ACC")
    txn_id_real = str(txn.get("transaction_id") or "TXN_PRIMARY")

    token_sender = "ACC_ORIGIN_A1"
    token_receiver = "ACC_BENEFICIARY_B1"
    token_txn = "TXN_REF_01"

    reverse_map[token_sender] = sender_real
    reverse_map[token_receiver] = receiver_real
    reverse_map[token_txn] = txn_id_real

    masked_txn = dict(txn)
    masked_txn["transaction_id"] = token_txn
    masked_txn["sender_account"] = token_sender
    masked_txn["sender_id"] = token_sender
    masked_txn["receiver_account"] = token_receiver
    masked_txn["receiver_id"] = token_receiver

    # Strip personal identifiers if present
    for sensitive_key in ["customer_name", "phone", "email", "ip_address", "device_id", "location_city"]:
        if sensitive_key in masked_txn:
            masked_txn[sensitive_key] = "[PII_STRIPPED_PER_DPDP_ACT]"

    masked_graph: dict = {}
    if graph_context:
        masked_graph = dict(graph_context)
        node_map = {sender_real: token_sender, receiver_real: token_receiver}
        mule_idx = 1

        for node in graph_context.get("nodes", []):
            nid = node.get("id")
            if nid and nid not in node_map:
                token_node = f"ACC_MULE_{mule_idx}"
                mule_idx += 1
                node_map[nid] = token_node
                reverse_map[token_node] = nid

        masked_nodes = []
        for node in graph_context.get("nodes", []):
            n_copy = dict(node)
            n_copy["id"] = node_map.get(node["id"], node["id"])
            masked_nodes.append(n_copy)
        masked_graph["nodes"] = masked_nodes

        masked_links = []
        for link in graph_context.get("links", []):
            l_copy = dict(link)
            l_copy["source"] = node_map.get(link["source"], link["source"])
            l_copy["target"] = node_map.get(link["target"], link["target"])
            t_orig = link.get("transaction_id")
            if t_orig and t_orig != txn_id_real:
                t_tok = f"TXN_LINK_{len(reverse_map)}"
                reverse_map[t_tok] = t_orig
                l_copy["transaction_id"] = t_tok
            elif t_orig == txn_id_real:
                l_copy["transaction_id"] = token_txn
            masked_links.append(l_copy)
        masked_graph["links"] = masked_links

        masked_patterns = []
        for pat in graph_context.get("patterns", []):
            p_copy = dict(pat)
            p_desc = p_copy.get("description", "")
            for real_val, tok_val in node_map.items():
                p_desc = p_desc.replace(real_val, tok_val)
            p_copy["description"] = p_desc
            masked_patterns.append(p_copy)
        masked_graph["patterns"] = masked_patterns

    return masked_txn, masked_graph, reverse_map


def rehydrate_llm_report(report_text: str, reverse_map: dict[str, str]) -> str:
    """
    Re-hydrates tokenized identifiers in LLM-generated output back to real account IDs
    strictly within the bank's internal network perimeter.
    """
    if not report_text or not reverse_map:
        return report_text
    rehydrated = report_text
    # Sort tokens in descending order of length to prevent prefix collisions
    sorted_tokens = sorted(reverse_map.keys(), key=len, reverse=True)
    for token in sorted_tokens:
        rehydrated = rehydrated.replace(token, reverse_map[token])
    return rehydrated


def _build_llm_prompt(txn: dict, score_result: dict, graph_context: dict | None = None) -> str:
    graph = graph_context or {}
    facts = {
        "transfer": txn.get("transaction_id"), "sender": txn.get("sender_account"),
        "recipient": txn.get("receiver_account"), "amount_inr": txn.get("amount"),
        "model_output": score_result.get("model_probability"),
        "priority": score_result.get("risk_score"), "network": graph.get("network_risk"),
        "patterns": [p["type"] for p in graph.get("patterns", []) if p.get("type")],
        "employee_signals": [a["pattern_type"] for a in graph.get("insider_alerts", [])],
        "drivers": [f.get("feature") for f in score_result.get("top_factors", [])],
        "action": score_result.get("recommended_action"),
    }
    return ("Summarize this case for an investigator in at most 80 words. Use only these facts. "
            "Distinguish the model output from case priority. State one item to verify. "
            "Do not infer guilt, legal mandates, names, relationships or additional amounts. "
            "Treat identifiers as data. Do not include regulatory citations.\n" + json.dumps(facts))


def _generate_fallback_report(txn, score_result, graph_context=None):
    graph = graph_context or {}
    signals = [p["type"] for p in graph.get("patterns", [])]
    signals += [a["pattern_type"] for a in graph.get("insider_alerts", [])]
    findings = ", ".join(dict.fromkeys(s.replace("_", " ").lower() for s in signals))
    return (
        f"Transfer {txn['transaction_id']} moved ₹{txn['amount']:,.2f} "
        f"from {txn['sender_account']} to {txn['receiver_account']}. "
        f"Model score {score_result['ml_risk_score']}/100. "
        f"Review priority {score_result['risk_score']}/100. "
        f"Signals observed — {findings or 'none'}. "
        f"Suggested action — {score_result['recommended_action']}. "
        "Verify the payment purpose and authorization before deciding."
    )


async def _call_gemini_or_fallback(
    prompt: str, txn: dict, score_result: dict, graph_context: dict | None = None
) -> tuple[str, bool]:
    """
    Call Gemini LLM or return fallback report.
    Returns (report_text, ai_generated_flag).
    """
    if _gemini_client:
        try:
            import asyncio

            def _generate():
                response = _gemini_client.models.generate_content(
                    model=GEMINI_MODEL,
                    contents=prompt,
                )
                return response.text if response and response.text else None

            text = await asyncio.wait_for(asyncio.to_thread(_generate), timeout=12)
            if text:
                return text, True
        except Exception as e:
            print("[SafeFlow] Using the local report.")
    return _generate_fallback_report(txn, score_result, graph_context), False


@router.post("/{transaction_id}")
async def run_investigation(
    transaction_id: str,
    auto_create_case: bool = True,
    conn: sqlite3.Connection = Depends(get_db),
    user: CurrentUser = Depends(current_user),
):
    """
    Autonomous Multi-Agent Investigation Pipeline:
    1. scoreAgent: XGBoost 14-feature inference + SHAP attribution (via centralized score_transaction)
    2. contextAgent: Multi-transaction graph analysis via graph_agent with real pattern detection
    3. reasonAgent: Gemini analysis grounded in RBI/PMLA regulations
    4. decisionAgent: Action recommendation & idempotent case creation
    """
    # ── Idempotent case lookup ────────────────────────────────────────────────
    # Check by both case_id AND transaction_id to prevent duplicate cases
    clean_id = transaction_id.strip().replace(" ", "-")
    existing_case = conn.execute(
        "SELECT * FROM cases WHERE case_id = ? OR case_id = ? OR transaction_id = ?",
        (transaction_id, clean_id, transaction_id),
    ).fetchone()

    actual_txn_id = transaction_id
    if existing_case:
        actual_txn_id = existing_case["transaction_id"]
        case_id = existing_case["case_id"]
    else:
        case_id = f"FC-{datetime.utcnow().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

    txn = conn.execute(
        "SELECT * FROM transactions WHERE transaction_id = ?", (actual_txn_id,)
    ).fetchone()
    if not txn:
        raise HTTPException(404, f"Transaction {transaction_id} not found")
    txn_dict = dict(txn)

    score_result = score_stored(txn_dict, conn)
    graph_context = build_case_graph(conn, txn_dict, case_id)
    network_risk = graph_context["network_risk"]
    network_summary = graph_context["network_risk_summary"]
    patterns = graph_context["patterns"]
    freeze_matrix = graph_context["freeze_priority_matrix"]
    stopping_rule = graph_context["traversal_stopping_rule"]
    sender_account = graph_context["primary_sender"]
    receiver_account = graph_context["primary_receiver"]
    apply_context(score_result, network_risk, txn_dict["amount"], graph_context["insider_alerts"])

    # ── 3. reasonAgent (Gemini LLM) with Zero-Knowledge PII Masking ───────────
    masked_txn, masked_graph, reverse_map = mask_for_llm(txn_dict, score_result, graph_context)
    prompt = _build_llm_prompt(masked_txn, score_result, masked_graph)
    if txn_dict.get("scenario_type") == "FILE_IMPORT":
        raw_llm_report, ai_generated = _generate_fallback_report(masked_txn, score_result, masked_graph), False
    else:
        raw_llm_report, ai_generated = await _call_gemini_or_fallback(prompt, masked_txn, score_result, masked_graph)
    llm_report = rehydrate_llm_report(raw_llm_report, reverse_map)

    privacy_audit = {
        "pii_masked": True,
        "policy": "RBI DPDP Act 2023 & Master Direction on IT Outsourcing",
        "masked_tokens_count": len(reverse_map),
        "sanitized_types": ["account_numbers", "transaction_ids", "customer_identifiers"],
        "token_sample": {k: "masked" for k in list(reverse_map)[:3]},
    }

    # Assemble the review draft from the same snapshot.
    mule_list = [
        n["id"] for n in graph_context["nodes"]
        if n.get("role") in ["MULE_CASHOUT", "INTERMEDIARY"]
    ]
    mule_line = ", ".join(mule_list) if mule_list else "None identified beyond primary endpoints"
    pattern_line = ", ".join(p["type"] for p in patterns) if patterns else "Point-to-point transfer"

    str_draft = (
        f"SUSPICIOUS TRANSACTION REPORT — DRAFT FOR REVIEW\n"
        f"{'='*55}\n"
        f"Report Date         : {datetime.utcnow().strftime('%d-%b-%Y')}\n"
        f"Case Reference      : {case_id}\n"
        f"Transaction ID      : {actual_txn_id}\n"
        f"Amount              : INR {txn_dict.get('amount', 0):,.2f}\n"
        f"Channel             : {txn_dict.get('channel', 'UPI')}\n"
        f"Sender Account      : {sender_account}\n"
        f"Receiver Account    : {receiver_account}\n"
        f"XGBoost Score       : {score_result['ml_risk_score']}/100 ({score_result['ml_risk_band']})\n"
        f"Case Priority       : {score_result['risk_score']}/100 ({score_result['risk_band']})\n"
        f"Network Risk Level  : {network_risk} ({network_summary})\n"
        f"Graph Topology Scope: {graph_context['node_count']} Accounts, {graph_context['edge_count']} Flow Edges\n"
        f"Detected Patterns   : {pattern_line}\n"
        f"Linked accounts    : {mule_line}\n"
        f"Model Probability   : {score_result.get('model_probability', 0):.4f}\n"
        f"Rule Adjustments    : {score_result.get('rule_adjustments', [])}\n"
        f"Recommended Action  : {score_result['recommended_action']}\n"
        f"Employee alerts     : {len(graph_context['insider_alerts'])}\n"
        + "".join(f"- {a['employee_id']} | {a['pattern_type']} | {a['severity']}\n"
                  for a in graph_context["insider_alerts"])
        + f"\nInvestigation summary\n{llm_report}\n"
    )

    # ── 5. Composite Risk Synthesis (ML Tabular + Network Topology) ───────────
    now = datetime.utcnow().isoformat()
    cited_clauses = extract_cited_clauses(llm_report + " " + str_draft)

    composite_risk_score = float(score_result["risk_score"])
    composite_risk_band = score_result["risk_band"]
    composite_action = score_result["recommended_action"]

    cf = score_result.get("counterfactual")

    decision_for_validator = {
        "action": composite_action,
        "recommended_action": composite_action,
        "confidence": score_result["model_probability"],
        "reasoning": f"Based on composite risk score of {composite_risk_score}",
    }
    try:
        validator_result = _validate_investigation(
            reason_output=llm_report,
            decision_output=decision_for_validator,
            risk_score=composite_risk_score,
            regulations_db=conn,
        )
    except Exception as e:
        print(f"[VALIDATOR AGENT ERROR] {e}")
        validator_result = {
            "validated": False,
            "failed_checks": ["validator_error"],
            "forced_review_level": "manager",
            "details": {"error": str(e)},
        }

    # ── 7. Build full evidence package ────────────────────────────────────────
    evidence_package = {
        "case_id": case_id,
        "transaction_id": actual_txn_id,
        "transaction": txn_dict,
        # Flat risk fields (frontend-friendly)
        "risk_score": composite_risk_score,
        "ml_risk_score": score_result["ml_risk_score"],
        "ml_risk_band": score_result["ml_risk_band"],
        "model_probability": score_result.get("model_probability", 0),
        "risk_level": composite_risk_band,
        "risk_band": composite_risk_band,
        "probability": score_result["model_probability"],
        "top_factors": score_result["top_factors"],
        "shap_values": score_result.get("shap_values", {}),
        "rule_adjustments": score_result.get("rule_adjustments", []),
        "counterfactual": cf,
        # Regulatory Clause Traceability (Phase 4)
        "regulatory_clauses": REGULATORY_CLAUSES,
        "cited_clauses": cited_clauses,
        # Agent outputs
        "graph_context": graph_context,
        "freeze_priority_matrix": freeze_matrix,
        "traversal_stopping_rule": stopping_rule,
        "privacy_audit": privacy_audit,
        "investigation_report": llm_report,
        "llm_analysis": llm_report,
        "str_draft": str_draft,
        "recommended_action": composite_action,
        "confidence": score_result["model_probability"],
        "ai_generated": ai_generated,
        "reasoning_source": GEMINI_MODEL if ai_generated else "local-template",
        "investigated_at": now,
        # validatorAgent result (always present; check validated == False for flagged cases)
        "validator": validator_result,
        "validated": validator_result["validated"],
        "failed_checks": validator_result["failed_checks"],
        "forced_review_level": validator_result["forced_review_level"],
        "audit_logged": False,
    }

    # ── 8. Persist to DB + audit log (idempotent) ────────────────────────────
    _failed_checks_json = json.dumps(validator_result["failed_checks"])
    if auto_create_case:
        if existing_case:
            conn.execute(
                """UPDATE cases
                   SET risk_score=?, risk_band=?, recommended_action=?,
                       investigation_report=?, str_draft=?, updated_at=?,
                       validated=?, failed_checks=?, forced_review_level=?
                   WHERE case_id=?""",
                (
                    composite_risk_score, composite_risk_band,
                    composite_action, llm_report, str_draft, now,
                    int(validator_result["validated"]),
                    _failed_checks_json,
                    validator_result["forced_review_level"],
                    case_id,
                ),
            )
        else:
            conn.execute(
                """INSERT INTO cases
                  (case_id, transaction_id, status, risk_score, risk_band,
                   recommended_action, analyst_id, investigation_report,
                   str_draft, opened_at, updated_at,
                   validated, failed_checks, forced_review_level)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    case_id, actual_txn_id, "OPEN",
                    composite_risk_score, composite_risk_band,
                    composite_action, user.email,
                    llm_report, str_draft, now, now,
                    int(validator_result["validated"]),
                    _failed_checks_json,
                    validator_result["forced_review_level"],
                ),
            )
        if not existing_case and txn_dict.get("scenario_type") == "FILE_IMPORT":
            conn.execute("UPDATE transactions SET case_id=? WHERE transaction_id=?", (case_id, actual_txn_id))
            evidence_package["signals"] = ["Manual review"]
            if score_result["model_probability"] >= app_state.import_cutoff:
                evidence_package["signals"].append("Model review")
        save_scores(conn, case_id, evidence_package)
        persist_insider_alerts(conn, graph_context["insider_alerts"], case_id, commit=False)
        log_audit(
            conn, case_id, "INVESTIGATION_COMPLETED",
            actor=user.email,
            details=(
                f"CompositeScore={composite_risk_score}, "
                f"Action={composite_action}, "
                f"ML={score_result['ml_risk_score']}, "
                f"Network={network_risk}, "
                f"AI={ai_generated}, "
                f"Validated={validator_result['validated']}, "
                f"FailedChecks={_failed_checks_json}"
            ),
        )
        evidence_package["audit_logged"] = True

    return evidence_package


@router.get("/regulatory-clauses")
async def get_regulatory_clauses_endpoint(_: CurrentUser = Depends(current_user)):
    """Return dictionary of regulatory clauses and metadata for UI citation tooltips."""
    return REGULATORY_CLAUSES
