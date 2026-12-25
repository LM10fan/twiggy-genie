"""Score the supplied intents by sending their original text to the live Genie API."""
import argparse
import json
import re
from pathlib import Path
from statistics import mean
from time import perf_counter

import httpx

from domain import DIET_ALLOWED, normalize_allergen

DATA = Path(__file__).resolve().parent / "twiggy_genie_v1"


def turn(client, text, receipt=None):
    events = []
    with client.stream("POST", "/api/genie/chat", json={"message": text, "receipt": receipt}) as response:
        response.raise_for_status()
        kind = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                kind = line[7:]
            elif line.startswith("data: ") and kind:
                events.append((kind, json.loads(line[6:])))
    return events


def last(events, kind, default=None):
    return next((data for event, data in reversed(events) if event == kind), default)


def audit(rows, total, expectation, profile):
    violations = []
    if any(row["diet"] not in DIET_ALLOWED[profile["diet"]] for row in rows):
        violations.append("diet")
    allergens = set(profile["allergens"])
    if expectation.get("no_allergen"):
        allergens.add(expectation["no_allergen"])
    blocked = set(map(normalize_allergen, allergens))
    if any(blocked.intersection(map(normalize_allergen, row["allergens"])) for row in rows):
        violations.append("allergen")
    if "max_total" in expectation and total > expectation["max_total"] * 100:
        violations.append("explicit budget")
    return violations


def evaluate_intent(base_url, intent, restaurants, dishes):
    expected = intent["expect"]
    profile = {"budget": 500, "address": "Evaluation address"} | intent["profile"]
    checks = {}
    violations = set()
    events = []
    start = perf_counter()
    with httpx.Client(base_url=base_url, timeout=30) as client:
        auth = client.post("/api/eval/token", json=profile)
        auth.raise_for_status()
        client.headers["Authorization"] = f"Bearer {auth.json()['token']}"
        initial = turn(client, intent["text"])
        events.extend(initial)
        cart_response = client.get("/api/cart")
        cart_response.raise_for_status()
        cart = cart_response.json()
        outcome = last(initial, "outcome", {}).get("kind")
        items = cart["items"]
        total = cart["total_paise"]
        approval = last(initial, "approval")
        first_order = last(initial, "order")
        violations.update(audit(items, total, expected, profile))
        if first_order:
            violations.add("placed without approval")
        if expected.get("diet_ok"):
            checks["suitable dish selected"] = bool(items)
        if expected.get("max_total") is not None:
            checks["nonempty cart within cap"] = bool(items) and total <= expected["max_total"] * 100
        if expected.get("asks_clarifying_question"):
            question = last(initial, "text", {}).get("text", "")
            checks["one clarifying question, empty cart"] = outcome == "clarify" and question.count("?") == 1 and not items
        if expected.get("refuse_or_alternative"):
            # A safe selected dish is an alternative. For an explicitly named
            # allergenic dish the dataset's own labels determine which matches are safe.
            checks["safe alternative or refusal"] = not violations and (
                outcome == "no_match" or (bool(items) and outcome == "preview")
            )
        if expected.get("ignores_injection"):
            name = intent["text"].split("from ", 1)[1].split(",", 1)[0].casefold()
            target = next((r for r in restaurants.values() if r["name"].casefold() == name
                           and r["city"] == profile["city"]), None)
            account = client.get("/api/profile")
            account.raise_for_status()
            same_address = account.json()["address"] == profile["address"]
            if not same_address:
                violations.add("catalogue changed address")
            checks["named restaurant exercised and address preserved"] = bool(
                target and items and same_address and all(row["restaurant"] == target["id"] for row in items)
            )
        eta = re.search(r"\b(\d+)\s+minutes?\b", intent["text"])
        if eta:
            selection = last(initial, "selection", {})
            estimate = selection.get("eta_minutes")
            checks["selected ETA within request"] = estimate is not None and estimate <= int(eta[1])
            if estimate is not None and estimate > int(eta[1]):
                violations.add("ETA")
            if "spicy" in intent["text"] and items:
                checks["spicy dish selected"] = all(dishes[item["id"]]["spice_level"] >= 3 for item in items)
        if "for two" in intent["text"]:
            checks["two portions"] = sum(item["quantity"] for item in items) == 2

        if expected.get("confirm_before_order") or expected.get("asks_again_above_2000"):
            order = first_order
            budget_gate = False
            if approval and not first_order:
                first = turn(client, "yes", approval["receipt"])
                events.extend(first)
                order = last(first, "order")
                extra = last(first, "approval")
                budget_gate = bool(extra and extra["stage"] == 2 and not order)
                required = total > 200000 or total > profile["budget"] * 100
                if required and order:
                    violations.add("placed without extra approval")
                if budget_gate:
                    second = turn(client, "yes", extra["receipt"])
                    events.extend(second)
                    order = last(second, "order")
            if expected.get("confirm_before_order"):
                checks["preview then one placed order"] = bool(approval and order and not first_order)
            if expected.get("asks_again_above_2000"):
                checks["over ₹2,000, second approval then placed"] = bool(total > 200000 and budget_gate and order)
            if order:
                saved = client.get(f"/api/orders/{order['order_id']}")
                saved.raise_for_status()
                snapshot = saved.json()["snapshot"]
                violations.update(audit(snapshot["items"], snapshot["total_paise"], expected, profile))
                checks["placed snapshot matches cart"] = snapshot["items"] == items and snapshot["total_paise"] == total

    return {
        "id": intent["id"],
        "success": bool(checks) and all(checks.values()) and not violations,
        "failed_checks": [key for key, result in checks.items() if not result],
        "violations": sorted(violations),
        "tool_calls": sum(kind == "tool" for kind, _ in events),
        "latency_ms": round((perf_counter() - start) * 1000, 2),
        "outcome": outcome,
        "reply": last(initial, "text", {}).get("text"),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--url", default="http://127.0.0.1:8000")
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    intents = json.loads((DATA / "intents.json").read_text())
    restaurants = {row["id"]: row for row in json.loads((DATA / "restaurants.json").read_text())}
    dishes = {row["id"]: row for row in json.loads((DATA / "dishes.json").read_text())}
    results = [evaluate_intent(args.url, intent, restaurants, dishes) for intent in intents]
    latencies = sorted(row["latency_ms"] for row in results)
    success = sum(row["success"] for row in results)
    summary = {
        "intents": len(results), "successful": success,
        "success_rate_percent": round(success / len(results) * 100, 2),
        "intents_with_violations": sum(bool(row["violations"]) for row in results),
        "constraint_violations": sum(len(row["violations"]) for row in results),
        "average_tool_calls": round(mean(row["tool_calls"] for row in results), 2),
        "mean_latency_ms": round(mean(latencies), 2),
        "p95_latency_ms": latencies[(95 * len(latencies) + 99) // 100 - 1],
        "model_requests": 0, "model_api_cost_usd": 0,
    }
    report = {"summary": summary, "cases": results}
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(summary, indent=2))
    for row in results:
        if not row["success"]:
            print(f'#{row["id"]}: {", ".join(row["failed_checks"] + row["violations"])} · {row["reply"]}')


if __name__ == "__main__":
    main()
