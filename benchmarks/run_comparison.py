"""
AskAnswers Side-by-Side Benchmark

Hits both deployed (dev) and local APIs with all test queries,
then saves results to a single Excel sheet for side-by-side comparison.

Usage:
    python benchmarks/run_comparison.py

Output:
    benchmarks/comparison_results.xlsx
"""

import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import requests
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


# ─── Configuration ───────────────────────────────────────────────────────────

DEPLOYED_URL = "http://localhost:8000/askanswers-be/api/v1"
LOCAL_URL = "http://127.0.0.1:8081/askanswers-be/api/v1"
USER_ID = "1"
ROLE = "customers"
DATASET_PATH = Path(__file__).parent.parent / "Eval Sheet - AskAnswers.xlsx"
OUTPUT_PATH = Path(__file__).parent / "comparison_results.xlsx"


# ─── Helpers ─────────────────────────────────────────────────────────────────

def load_eval_dataset(filepath: Path) -> list:
    """Load test questions from the eval Excel file."""
    wb = load_workbook(str(filepath), read_only=True)
    ws = wb.active
    dataset = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        question = row[0]
        if not question:
            continue
        dataset.append({
            "question": str(question).strip(),
            "expected_resource": str(row[1] or "").strip(),
            "expected_content": str(row[2] or "").strip(),
        })
    wb.close()
    return dataset


def compute_accuracy(response_text: str, expected_content: str) -> float:
    """TF-IDF cosine similarity between response and expected content."""
    if not response_text or not expected_content:
        return 0.0
    try:
        vectorizer = TfidfVectorizer(stop_words="english")
        tfidf_matrix = vectorizer.fit_transform([response_text, expected_content])
        score = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:]).flatten()[0]
        return round(float(score), 4)
    except Exception:
        return 0.0


def check_source_match(response_text: str, expected_resource: str) -> bool:
    """Check if expected KB number appears in the response."""
    if not expected_resource:
        return False
    kb_number = expected_resource.split(" ")[0]
    return kb_number.lower() in response_text.lower()


def hit_endpoint(url: str, question: str) -> dict:
    """POST to /converse and return latency + response."""
    params = {
        "query": question,
        "thread_id": 0,
        "role": ROLE,
        "user_id": USER_ID,
    }
    start = time.time()
    try:
        resp = requests.post(
            f"{url}/converse",
            params=params,
            headers={"accept": "application/json"},
            data="",
            timeout=60,
        )
        latency = round(time.time() - start, 3)
        if resp.status_code == 200:
            data = resp.json()
            return {
                "status": "success",
                "latency": latency,
                "content": data.get("content", ""),
                "thread_id": data.get("thread_id"),
            }
        else:
            return {"status": f"HTTP {resp.status_code}", "latency": latency, "content": "", "thread_id": None}
    except requests.exceptions.Timeout:
        return {"status": "TIMEOUT", "latency": round(time.time() - start, 3), "content": "", "thread_id": None}
    except Exception as e:
        return {"status": f"ERROR: {str(e)[:80]}", "latency": round(time.time() - start, 3), "content": "", "thread_id": None}


# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    print(f"Loading dataset from: {DATASET_PATH}")
    dataset = load_eval_dataset(DATASET_PATH)
    print(f"Loaded {len(dataset)} questions\n")

    results = []

    for i, item in enumerate(dataset, 1):
        q = item["question"]
        print(f"[{i}/{len(dataset)}] {q[:65]}...")

        # Hit deployed
        print(f"  Deployed...", end=" ", flush=True)
        deployed = hit_endpoint(DEPLOYED_URL, q)
        print(f"{deployed['status']} ({deployed['latency']}s)")

        # Hit local
        print(f"  Local...", end=" ", flush=True)
        local = hit_endpoint(LOCAL_URL, q)
        print(f"{local['status']} ({local['latency']}s)")

        # Accuracy
        deployed_accuracy = compute_accuracy(deployed["content"], item["expected_content"])
        local_accuracy = compute_accuracy(local["content"], item["expected_content"])

        # Source match
        deployed_source = check_source_match(deployed["content"], item["expected_resource"])
        local_source = check_source_match(local["content"], item["expected_resource"])

        results.append({
            "question": q,
            "expected_resource": item["expected_resource"],
            "deployed_status": deployed["status"],
            "deployed_latency": deployed["latency"],
            "deployed_accuracy": deployed_accuracy,
            "deployed_source_match": deployed_source,
            "deployed_response": deployed["content"][:500],
            "local_status": local["status"],
            "local_latency": local["latency"],
            "local_accuracy": local_accuracy,
            "local_source_match": local_source,
            "local_response": local["content"][:500],
            "latency_diff": round(local["latency"] - deployed["latency"], 3),
            "accuracy_diff": round(local_accuracy - deployed_accuracy, 4),
        })
        print()

    # ─── Write Excel ─────────────────────────────────────────────────────────
    print("Writing results to Excel...")
    wb = Workbook()

    # Sheet 1: Side-by-side comparison
    ws = wb.active
    ws.title = "Comparison"

    headers = [
        "Question",
        "Expected Resource",
        "Deployed Status",
        "Deployed Latency (s)",
        "Deployed Accuracy",
        "Deployed Source Match",
        "Local Status",
        "Local Latency (s)",
        "Local Accuracy",
        "Local Source Match",
        "Latency Diff (Local - Deployed)",
        "Accuracy Diff (Local - Deployed)",
        "Deployed Response (truncated)",
        "Local Response (truncated)",
    ]

    header_font = Font(bold=True)
    header_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")

    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill

    for row_idx, r in enumerate(results, 2):
        ws.cell(row=row_idx, column=1, value=r["question"])
        ws.cell(row=row_idx, column=2, value=r["expected_resource"])
        ws.cell(row=row_idx, column=3, value=r["deployed_status"])
        ws.cell(row=row_idx, column=4, value=r["deployed_latency"])
        ws.cell(row=row_idx, column=5, value=r["deployed_accuracy"])
        ws.cell(row=row_idx, column=6, value="Yes" if r["deployed_source_match"] else "No")
        ws.cell(row=row_idx, column=7, value=r["local_status"])
        ws.cell(row=row_idx, column=8, value=r["local_latency"])
        ws.cell(row=row_idx, column=9, value=r["local_accuracy"])
        ws.cell(row=row_idx, column=10, value="Yes" if r["local_source_match"] else "No")
        ws.cell(row=row_idx, column=11, value=r["latency_diff"])
        ws.cell(row=row_idx, column=12, value=r["accuracy_diff"])
        ws.cell(row=row_idx, column=13, value=r["deployed_response"])
        ws.cell(row=row_idx, column=14, value=r["local_response"])

    # Sheet 2: Summary stats
    ws2 = wb.create_sheet("Summary")

    deployed_latencies = [r["deployed_latency"] for r in results if r["deployed_status"] == "success"]
    local_latencies = [r["local_latency"] for r in results if r["local_status"] == "success"]
    deployed_accuracies = [r["deployed_accuracy"] for r in results if r["deployed_status"] == "success"]
    local_accuracies = [r["local_accuracy"] for r in results if r["local_status"] == "success"]

    summary_headers = ["Metric", "Deployed (Dev)", "Local (Optimized)", "Difference"]
    for col, h in enumerate(summary_headers, 1):
        cell = ws2.cell(row=1, column=col, value=h)
        cell.font = header_font
        cell.fill = header_fill

    def safe_stat(arr, func):
        return round(float(func(arr)), 3) if arr else 0

    stats_rows = [
        ("Total Queries", len(results), len(results), ""),
        ("Successful", len(deployed_latencies), len(local_latencies), ""),
        ("", "", "", ""),
        ("Latency - Avg (s)", safe_stat(deployed_latencies, np.mean), safe_stat(local_latencies, np.mean), ""),
        ("Latency - P50 (s)", safe_stat(deployed_latencies, np.median), safe_stat(local_latencies, np.median), ""),
        ("Latency - P95 (s)", safe_stat(deployed_latencies, lambda x: np.percentile(x, 95)), safe_stat(local_latencies, lambda x: np.percentile(x, 95)), ""),
        ("Latency - P99 (s)", safe_stat(deployed_latencies, lambda x: np.percentile(x, 99)), safe_stat(local_latencies, lambda x: np.percentile(x, 99)), ""),
        ("Latency - Min (s)", safe_stat(deployed_latencies, np.min), safe_stat(local_latencies, np.min), ""),
        ("Latency - Max (s)", safe_stat(deployed_latencies, np.max), safe_stat(local_latencies, np.max), ""),
        ("", "", "", ""),
        ("Accuracy - Avg", safe_stat(deployed_accuracies, np.mean), safe_stat(local_accuracies, np.mean), ""),
        ("Accuracy - Median", safe_stat(deployed_accuracies, np.median), safe_stat(local_accuracies, np.median), ""),
        ("Accuracy - Min", safe_stat(deployed_accuracies, np.min), safe_stat(local_accuracies, np.min), ""),
        ("Accuracy - Max", safe_stat(deployed_accuracies, np.max), safe_stat(local_accuracies, np.max), ""),
    ]

    for row_idx, (metric, deployed_val, local_val, diff) in enumerate(stats_rows, 2):
        ws2.cell(row=row_idx, column=1, value=metric)
        ws2.cell(row=row_idx, column=2, value=deployed_val)
        ws2.cell(row=row_idx, column=3, value=local_val)
        if isinstance(deployed_val, (int, float)) and isinstance(local_val, (int, float)) and deployed_val and local_val:
            ws2.cell(row=row_idx, column=4, value=round(local_val - deployed_val, 4))

    wb.save(str(OUTPUT_PATH))
    print(f"\nResults saved to: {OUTPUT_PATH}")
    print("Open the Excel file — Sheet 1 has per-query comparison, Sheet 2 has summary stats.")


if __name__ == "__main__":
    main()
