"""
Run all test questions from 'AskAnswers Test questions.xlsx' against the deployed endpoint
and record accuracy (TF-IDF cosine similarity) and latency for each query.

Usage:
    python benchmarks/run_test_questions.py
"""

import time
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import requests
from openpyxl import load_workbook
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# Configuration
BASE_URL = "http://localhost:8000/askanswers-be/api/v1"
USER_ID = "benchmark-test-1"
ROLE = "customers"
THREAD_ID = "0"
TIMEOUT = 60  # seconds per request

DATASET_PATH = Path(__file__).parent.parent / "AskAnswers Test questions.xlsx"


def load_questions():
    """Load test questions from Excel."""
    wb = load_workbook(str(DATASET_PATH), read_only=True)
    ws = wb.active
    questions = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[0]:
            questions.append({
                "question": str(row[0]).strip(),
                "expected_resource": str(row[1] or "").strip(),
                "expected_content": str(row[2] or "").strip(),
            })
    wb.close()
    return questions


def compute_accuracy(response_text: str, expected_content: str) -> float:
    """Compute cosine similarity between response and expected content using TF-IDF."""
    if not response_text or not expected_content:
        return 0.0
    corpus = [response_text, expected_content]
    vectorizer = TfidfVectorizer(stop_words="english")
    try:
        tfidf_matrix = vectorizer.fit_transform(corpus)
        similarity = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:]).flatten()[0]
        return round(float(similarity), 4)
    except Exception:
        return 0.0


def run_query(question: str) -> dict:
    """Run a single query against the endpoint."""
    params = {
        "query": question,
        "thread_id": THREAD_ID,
        "role": ROLE,
        "user_id": USER_ID,
    }
    start = time.time()
    try:
        resp = requests.post(f"{BASE_URL}/converse", params=params, timeout=TIMEOUT)
        latency = round(time.time() - start, 3)
        if resp.status_code == 200:
            data = resp.json()
            return {"status": "success", "latency": latency, "data": data}
        else:
            return {"status": f"error_{resp.status_code}", "latency": latency, "data": None}
    except requests.exceptions.Timeout:
        return {"status": "timeout", "latency": round(time.time() - start, 3), "data": None}
    except Exception as e:
        return {"status": f"error: {str(e)[:100]}", "latency": round(time.time() - start, 3), "data": None}


def main():
    print(f"{'='*70}")
    print(f"  AskAnswers Test Questions Benchmark")
    print(f"  Endpoint: {BASE_URL}")
    print(f"  Timestamp: {datetime.now().isoformat()}")
    print(f"{'='*70}\n")

    questions = load_questions()
    print(f"Loaded {len(questions)} test questions\n")

    results = []
    for i, item in enumerate(questions, 1):
        q = item["question"]
        print(f"[{i:2d}/{len(questions)}] {q[:65]}...")

        result = run_query(q)
        latency = result["latency"]

        if result["status"] == "success" and result["data"]:
            content = result["data"].get("content", "")
            accuracy = compute_accuracy(content, item["expected_content"])
            thread_id = result["data"].get("thread_id", "")
            sources = result["data"].get("sources", [])
        else:
            content = ""
            accuracy = 0.0
            thread_id = ""
            sources = []

        results.append({
            "index": i,
            "question": q,
            "expected_resource": item["expected_resource"],
            "latency_seconds": latency,
            "accuracy_score": accuracy,
            "status": result["status"],
            "response_preview": content[:200] if content else "",
            "sources": sources,
            "thread_id": thread_id,
        })

        status_icon = "OK" if result["status"] == "success" else "FAIL"
        print(f"       {status_icon} | Latency: {latency:.2f}s | Accuracy: {accuracy:.4f}")
        print()

    # Compute summary statistics
    successful = [r for r in results if r["status"] == "success"]
    latencies = [r["latency_seconds"] for r in successful]
    accuracies = [r["accuracy_score"] for r in successful]

    print(f"\n{'='*70}")
    print(f"  SUMMARY")
    print(f"{'='*70}")
    print(f"  Total queries:      {len(results)}")
    print(f"  Successful:         {len(successful)}")
    print(f"  Failed:             {len(results) - len(successful)}")

    if latencies:
        lat_arr = np.array(latencies)
        acc_arr = np.array(accuracies)
        print(f"\n  LATENCY (seconds):")
        print(f"    Average:          {np.mean(lat_arr):.3f}")
        print(f"    Median (P50):     {np.percentile(lat_arr, 50):.3f}")
        print(f"    P95:              {np.percentile(lat_arr, 95):.3f}")
        print(f"    P99:              {np.percentile(lat_arr, 99):.3f}")
        print(f"    Min:              {np.min(lat_arr):.3f}")
        print(f"    Max:              {np.max(lat_arr):.3f}")
        print(f"\n  ACCURACY (TF-IDF cosine similarity):")
        print(f"    Average:          {np.mean(acc_arr):.4f}")
        print(f"    Median:           {np.median(acc_arr):.4f}")
        print(f"    Min:              {np.min(acc_arr):.4f}")
        print(f"    Max:              {np.max(acc_arr):.4f}")
    print(f"{'='*70}")

    # Per-question table
    print(f"\n{'='*70}")
    print(f"  PER-QUESTION RESULTS")
    print(f"{'='*70}")
    print(f"{'#':<4} {'Latency':<10} {'Accuracy':<10} {'Status':<10} Question")
    print(f"{'-'*4} {'-'*10} {'-'*10} {'-'*10} {'-'*40}")
    for r in results:
        print(f"{r['index']:<4} {r['latency_seconds']:<10.3f} {r['accuracy_score']:<10.4f} {r['status']:<10} {r['question'][:50]}")

    # Save detailed results to JSON
    output_path = Path(__file__).parent / f"test_results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    report = {
        "timestamp": datetime.now().isoformat(),
        "config": {
            "url": BASE_URL,
            "user_id": USER_ID,
            "role": ROLE,
            "total_questions": len(questions),
        },
        "summary": {
            "total": len(results),
            "successful": len(successful),
            "failed": len(results) - len(successful),
            "latency_avg": round(float(np.mean(latencies)), 3) if latencies else None,
            "latency_p50": round(float(np.percentile(latencies, 50)), 3) if latencies else None,
            "latency_p95": round(float(np.percentile(latencies, 95)), 3) if latencies else None,
            "accuracy_avg": round(float(np.mean(accuracies)), 4) if accuracies else None,
            "accuracy_median": round(float(np.median(accuracies)), 4) if accuracies else None,
        },
        "results": results,
    }
    with open(output_path, "w") as f:
        json.dump(report, f, indent=2, default=str)
    print(f"\nDetailed results saved to: {output_path}")


if __name__ == "__main__":
    main()
