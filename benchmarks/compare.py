"""
AskAnswers Benchmark Comparison

Loads two benchmark JSON reports and prints a side-by-side comparison table.

Usage:
    python compare.py benchmark_before_*.json benchmark_after_*.json
"""

import argparse
import json
import sys


def load_report(filepath: str) -> dict:
    with open(filepath, "r") as f:
        return json.load(f)


def print_comparison(before: dict, after: dict):
    b_stats = before["stats"]
    a_stats = after["stats"]

    b_label = before.get("label", "Before")
    a_label = after.get("label", "After")

    def delta(b_val, a_val, lower_is_better=True):
        diff = a_val - b_val
        pct = (diff / b_val * 100) if b_val != 0 else 0
        arrow = "v" if diff < 0 else "^"
        if lower_is_better:
            indicator = "BETTER" if diff < 0 else "WORSE"
        else:
            indicator = "BETTER" if diff > 0 else "WORSE"
        return f"{diff:+.3f} ({pct:+.1f}%) {indicator}"

    print(f"\n{'='*72}")
    print(f"  BENCHMARK COMPARISON: {b_label} vs {a_label}")
    print(f"{'='*72}")
    print(f"  {'Metric':<28} {'Before':>12} {'After':>12} {'Delta':>18}")
    print(f"  {'-'*28} {'-'*12} {'-'*12} {'-'*18}")

    # Latency
    print(f"\n  LATENCY (seconds) - lower is better:")
    for key in ["avg", "p50", "p95", "p99", "min", "max"]:
        b_val = b_stats["latency"][key]
        a_val = a_stats["latency"][key]
        d = delta(b_val, a_val, lower_is_better=True)
        print(f"    {key:<26} {b_val:>12.3f} {a_val:>12.3f} {d:>18}")

    # Accuracy
    print(f"\n  ACCURACY (cosine similarity) - higher is better:")
    for key in ["avg", "median", "min", "max"]:
        b_val = b_stats["accuracy"][key]
        a_val = a_stats["accuracy"][key]
        d = delta(b_val, a_val, lower_is_better=False)
        print(f"    {key:<26} {b_val:>12.4f} {a_val:>12.4f} {d:>18}")

    # Source match
    b_src = b_stats.get("source_match_rate", 0)
    a_src = a_stats.get("source_match_rate", 0)
    d = delta(b_src, a_src, lower_is_better=False)
    print(f"\n  SOURCE MATCH RATE - higher is better:")
    print(f"    {'rate':<26} {b_src*100:>11.1f}% {a_src*100:>11.1f}% {d:>18}")

    # Summary
    print(f"\n  SUMMARY:")
    print(f"    {'queries (before)':<26} {b_stats['total_queries']:>12}")
    print(f"    {'queries (after)':<26} {a_stats['total_queries']:>12}")
    print(f"    {'success (before)':<26} {b_stats['successful_queries']:>12}")
    print(f"    {'success (after)':<26} {a_stats['successful_queries']:>12}")

    # Verdict
    latency_improved = a_stats["latency"]["p95"] < b_stats["latency"]["p95"]
    accuracy_maintained = a_stats["accuracy"]["avg"] >= (b_stats["accuracy"]["avg"] - 0.02)

    print(f"\n  {'='*68}")
    if latency_improved and accuracy_maintained:
        print(f"  VERDICT: PASS - Latency improved, accuracy maintained")
    elif latency_improved and not accuracy_maintained:
        print(f"  VERDICT: WARNING - Latency improved but accuracy degraded")
    elif not latency_improved and accuracy_maintained:
        print(f"  VERDICT: NEUTRAL - No latency improvement, accuracy maintained")
    else:
        print(f"  VERDICT: FAIL - No latency improvement and accuracy degraded")
    print(f"  {'='*68}\n")


def main():
    parser = argparse.ArgumentParser(description="Compare two benchmark reports side-by-side")
    parser.add_argument("before", help="Path to 'before' benchmark JSON report")
    parser.add_argument("after", help="Path to 'after' benchmark JSON report")
    args = parser.parse_args()

    before = load_report(args.before)
    after = load_report(args.after)

    print_comparison(before, after)


if __name__ == "__main__":
    main()
