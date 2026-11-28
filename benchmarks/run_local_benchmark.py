"""
Hit local /converse with all 40 test questions asynchronously,
log responses + latency to an Excel sheet.

Usage:
    python benchmarks/run_local_benchmark.py
"""

import asyncio
import time
from datetime import datetime
from pathlib import Path

import aiohttp
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill


LOCAL_URL = "http://127.0.0.1:8081/askanswers-be/api/v1/converse"
USER_ID = "1"
ROLE = "customers"
DATASET_PATH = Path(__file__).parent.parent / "Eval Sheet - AskAnswers.xlsx"
OUTPUT_PATH = Path(__file__).parent / f"local_results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
CONCURRENCY = 5  # max parallel requests


def load_eval_dataset(filepath: Path) -> list:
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


async def hit_converse(session: aiohttp.ClientSession, question: str, index: int, total: int) -> dict:
    params = {
        "query": question,
        "thread_id": 0,
        "role": ROLE,
        "user_id": USER_ID,
    }
    start = time.time()
    try:
        async with session.post(LOCAL_URL, params=params, headers={"accept": "application/json"}, data="") as resp:
            latency = round(time.time() - start, 3)
            if resp.status == 200:
                data = await resp.json()
                print(f"  [{index}/{total}] OK {latency}s - {question[:50]}...")
                return {
                    "status": "success",
                    "latency": latency,
                    "content": data.get("content", ""),
                    "thread_id": data.get("thread_id"),
                    "message_id": data.get("message_id"),
                }
            else:
                body = await resp.text()
                print(f"  [{index}/{total}] FAIL HTTP {resp.status} ({latency}s) - {question[:50]}...")
                return {"status": f"HTTP {resp.status}", "latency": latency, "content": body[:200], "thread_id": None, "message_id": None}
    except asyncio.TimeoutError:
        latency = round(time.time() - start, 3)
        print(f"  [{index}/{total}] TIMEOUT ({latency}s) - {question[:50]}...")
        return {"status": "TIMEOUT", "latency": latency, "content": "", "thread_id": None, "message_id": None}
    except Exception as e:
        latency = round(time.time() - start, 3)
        print(f"  [{index}/{total}] ERROR ({latency}s) - {question[:50]}...")
        return {"status": f"ERROR: {str(e)[:80]}", "latency": latency, "content": "", "thread_id": None, "message_id": None}


async def run_all(dataset: list) -> list:
    semaphore = asyncio.Semaphore(CONCURRENCY)
    timeout = aiohttp.ClientTimeout(total=60)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async def bounded_hit(item, idx):
            async with semaphore:
                result = await hit_converse(session, item["question"], idx, len(dataset))
                return {**item, **result}

        tasks = [bounded_hit(item, i) for i, item in enumerate(dataset, 1)]
        results = await asyncio.gather(*tasks)

    return list(results)


def save_to_excel(results: list, output_path: Path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Local Benchmark"

    headers = [
        "Question",
        "Expected Resource",
        "Expected Content",
        "Status",
        "Latency (s)",
        "Response",
        "Thread ID",
        "Message ID",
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
        ws.cell(row=row_idx, column=3, value=r["expected_content"])
        ws.cell(row=row_idx, column=4, value=r["status"])
        ws.cell(row=row_idx, column=5, value=r["latency"])
        ws.cell(row=row_idx, column=6, value=r["content"][:2000])
        ws.cell(row=row_idx, column=7, value=r.get("thread_id"))
        ws.cell(row=row_idx, column=8, value=r.get("message_id"))

    # Summary sheet
    ws2 = wb.create_sheet("Summary")
    successful = [r for r in results if r["status"] == "success"]
    latencies = [r["latency"] for r in successful]

    import numpy as np
    summary = [
        ("Total Queries", len(results)),
        ("Successful", len(successful)),
        ("Failed", len(results) - len(successful)),
        ("", ""),
        ("Avg Latency (s)", round(float(np.mean(latencies)), 3) if latencies else "N/A"),
        ("P50 Latency (s)", round(float(np.median(latencies)), 3) if latencies else "N/A"),
        ("P95 Latency (s)", round(float(np.percentile(latencies, 95)), 3) if latencies else "N/A"),
        ("P99 Latency (s)", round(float(np.percentile(latencies, 99)), 3) if latencies else "N/A"),
        ("Min Latency (s)", round(float(np.min(latencies)), 3) if latencies else "N/A"),
        ("Max Latency (s)", round(float(np.max(latencies)), 3) if latencies else "N/A"),
    ]

    for col, h in enumerate(["Metric", "Value"], 1):
        cell = ws2.cell(row=1, column=col, value=h)
        cell.font = header_font
        cell.fill = header_fill

    for row_idx, (metric, value) in enumerate(summary, 2):
        ws2.cell(row=row_idx, column=1, value=metric)
        ws2.cell(row=row_idx, column=2, value=value)

    wb.save(str(output_path))


async def main():
    print(f"Loading dataset from: {DATASET_PATH}")
    dataset = load_eval_dataset(DATASET_PATH)
    print(f"Loaded {len(dataset)} questions")
    print(f"Hitting local API: {LOCAL_URL}")
    print(f"Concurrency: {CONCURRENCY}\n")

    start = time.time()
    results = await run_all(dataset)
    total_time = round(time.time() - start, 1)

    print(f"\nAll {len(results)} queries complete in {total_time}s")

    save_to_excel(results, OUTPUT_PATH)
    print(f"Results saved to: {OUTPUT_PATH}")

    # Quick summary
    successful = [r for r in results if r["status"] == "success"]
    if successful:
        import numpy as np
        latencies = [r["latency"] for r in successful]
        print(f"\n  Success: {len(successful)}/{len(results)}")
        print(f"  Avg: {np.mean(latencies):.2f}s | P50: {np.median(latencies):.2f}s | P95: {np.percentile(latencies, 95):.2f}s")


if __name__ == "__main__":
    asyncio.run(main())
