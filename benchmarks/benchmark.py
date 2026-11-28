"""
AskAnswers Benchmarking Script

Runs the golden test set against the /converse endpoint and produces
a latency + accuracy comparison report.

Usage:
    python benchmark.py --url http://localhost:8000/askanswers-be/api/v1 --user-id test-user
    python benchmark.py --url http://localhost:8000/askanswers-be/api/v1 --user-id test-user --output results.json

Dependencies:
    pip install openpyxl requests scikit-learn numpy
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import requests
from openpyxl import load_workbook
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


def load_eval_dataset(filepath: str) -> list:
    """Load the evaluation dataset from Excel file."""
    wb = load_workbook(filepath, read_only=True)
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


def check_source_match(response_text: str, expected_resource: str) -> bool:
    """Check if the expected KB resource is referenced in the response sources."""
    if not expected_resource:
        return False
    kb_number = expected_resource.split(" ")[0] if expected_resource else ""
    return kb_number.lower() in response_text.lower()


def run_benchmark(url: str, user_id: str, role: str, dataset: list) -> list:
    """Run benchmark against the /converse endpoint."""
    results = []

    for i, item in enumerate(dataset, 1):
        print(f"  [{i}/{len(dataset)}] {item['question'][:60]}...", end=" ", flush=True)

        payload = {
            "query": item["question"],
            "user_id": user_id,
            "role": role,
        }

        start_time = time.time()
        try:
            resp = requests.post(f"{url}/converse", params=payload, timeout=30)
            latency = round(time.time() - start_time, 3)

            if resp.status_code == 200:
                data = resp.json()
                content = data.get("content", "")
                accuracy = compute_accuracy(content, item["expected_content"])
                source_match = check_source_match(content, item["expected_resource"])

                results.append({
                    "question": item["question"],
                    "expected_resource": item["expected_resource"],
                    "latency_seconds": latency,
                    "accuracy_score": accuracy,
                    "source_match": source_match,
                    "response_length": len(content),
                    "status": "success",
                    "thread_id": data.get("thread_id"),
                })
                print(f"OK {latency}s (accuracy: {accuracy:.2f})")
            else:
                results.append({
                    "question": item["question"],
                    "expected_resource": item["expected_resource"],
                    "latency_seconds": latency,
                    "accuracy_score": 0.0,
                    "source_match": False,
                    "response_length": 0,
                    "status": f"error_{resp.status_code}",
                    "thread_id": None,
                })
                print(f"FAIL HTTP {resp.status_code} ({latency}s)")

        except requests.exceptions.Timeout:
            latency = round(time.time() - start_time, 3)
            results.append({
                "question": item["question"],
                "expected_resource": item["expected_resource"],
                "latency_seconds": latency,
                "accuracy_score": 0.0,
                "source_match": False,
                "response_length": 0,
                "status": "timeout",
                "thread_id": None,
            })
            print(f"TIMEOUT ({latency}s)")

        except Exception as e:
            latency = round(time.time() - start_time, 3)
            results.append({
                "question": item["question"],
                "expected_resource": item["expected_resource"],
                "latency_seconds": latency,
                "accuracy_score": 0.0,
                "source_match": False,
                "response_length": 0,
                "status": f"error: {str(e)[:100]}",
                "thread_id": None,
            })
            print(f"ERROR: {str(e)[:50]} ({latency}s)")

    return results


def compute_stats(results: list) -> dict:
    """Compute aggregate statistics from benchmark results."""
    successful = [r for r in results if r["status"] == "success"]
    latencies = [r["latency_seconds"] for r in successful]
    accuracies = [r["accuracy_score"] for r in successful]
    source_matches = [r["source_match"] for r in successful]

    if not latencies:
        return {"error": "No successful requests"}

    latency_array = np.array(latencies)
    accuracy_array = np.array(accuracies)

    return {
        "total_queries": len(results),
        "successful_queries": len(successful),
        "failed_queries": len(results) - len(successful),
        "latency": {
            "avg": round(float(np.mean(latency_array)), 3),
            "p50": round(float(np.percentile(latency_array, 50)), 3),
            "p95": round(float(np.percentile(latency_array, 95)), 3),
            "p99": round(float(np.percentile(latency_array, 99)), 3),
            "min": round(float(np.min(latency_array)), 3),
            "max": round(float(np.max(latency_array)), 3),
        },
        "accuracy": {
            "avg": round(float(np.mean(accuracy_array)), 4),
            "min": round(float(np.min(accuracy_array)), 4),
            "max": round(float(np.max(accuracy_array)), 4),
            "median": round(float(np.median(accuracy_array)), 4),
        },
        "source_match_rate": round(sum(source_matches) / len(source_matches), 4) if source_matches else 0.0,
    }


def print_report(stats: dict, label: str = "Benchmark"):
    """Print a formatted report to console."""
    print(f"\n{'='*60}")
    print(f"  {label} Results")
    print(f"{'='*60}")
    print(f"  Queries: {stats['total_queries']} total, {stats['successful_queries']} success, {stats['failed_queries']} failed")
    print(f"\n  Latency (seconds):")
    print(f"    avg:  {stats['latency']['avg']}")
    print(f"    p50:  {stats['latency']['p50']}")
    print(f"    p95:  {stats['latency']['p95']}")
    print(f"    p99:  {stats['latency']['p99']}")
    print(f"    min:  {stats['latency']['min']}")
    print(f"    max:  {stats['latency']['max']}")
    print(f"\n  Accuracy (TF-IDF cosine similarity):")
    print(f"    avg:    {stats['accuracy']['avg']}")
    print(f"    median: {stats['accuracy']['median']}")
    print(f"    min:    {stats['accuracy']['min']}")
    print(f"    max:    {stats['accuracy']['max']}")
    print(f"\n  Source Match Rate: {stats['source_match_rate']*100:.1f}%")
    print(f"{'='*60}\n")


def main():
    parser = argparse.ArgumentParser(description="AskAnswers Benchmark Script")
    parser.add_argument("--url", required=True, help="Base URL (e.g., http://localhost:8000/askanswers-be/api/v1)")
    parser.add_argument("--user-id", required=True, help="User ID for requests")
    parser.add_argument("--role", default="customers", help="User role (default: customers)")
    parser.add_argument(
        "--dataset",
        default=str(Path(__file__).parent.parent / "Eval Sheet - AskAnswers.xlsx"),
        help="Path to evaluation Excel file",
    )
    parser.add_argument("--output", default=None, help="Path to save JSON report")
    parser.add_argument("--label", default="Benchmark", help="Label for this run (e.g., 'before', 'after')")
    args = parser.parse_args()

    print(f"\nLoading dataset from: {args.dataset}")
    dataset = load_eval_dataset(args.dataset)
    print(f"Loaded {len(dataset)} test questions\n")

    print(f"Running benchmark against: {args.url}")
    print(f"User ID: {args.user_id}, Role: {args.role}\n")
    results = run_benchmark(args.url, args.user_id, args.role, dataset)

    stats = compute_stats(results)
    print_report(stats, label=args.label)

    report = {
        "label": args.label,
        "timestamp": datetime.now().isoformat(),
        "config": {
            "url": args.url,
            "user_id": args.user_id,
            "role": args.role,
            "dataset": args.dataset,
            "total_questions": len(dataset),
        },
        "stats": stats,
        "results": results,
    }

    output_path = args.output or f"benchmark_{args.label.lower().replace(' ', '_')}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_path, "w") as f:
        json.dump(report, f, indent=2, default=str)
    print(f"Report saved to: {output_path}")


if __name__ == "__main__":
    main()
