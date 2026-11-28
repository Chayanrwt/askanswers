"""Extract questions from the test Excel file."""
from openpyxl import load_workbook
from pathlib import Path

filepath = Path(__file__).parent.parent / "AskAnswers Test questions.xlsx"
wb = load_workbook(str(filepath), read_only=True)
ws = wb.active

# Print headers
headers = [cell.value for cell in next(ws.iter_rows(min_row=1, max_row=1))]
print(f"Columns: {headers}")
print("---")

# Print all rows
count = 0
for row in ws.iter_rows(min_row=2, values_only=True):
    if row[0]:
        count += 1
        cols = [str(c)[:100] if c else "" for c in row]
        print(f"{count}: {cols}")

print(f"\n--- Total questions: {count} ---")
wb.close()
