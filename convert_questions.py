
import json
from pathlib import Path
from openpyxl import load_workbook

base = Path(__file__).parent
excel_file = base / "Python QB_New 9-12-19.xlsx"
output_file = base / "data" / "questions.json"

workbook = load_workbook(excel_file, data_only=True)
sheet = workbook["Sheet1"]

questions = []

for row_number, row in enumerate(
    sheet.iter_rows(min_row=2, values_only=True), start=2
):
    question, a, b, c, d, correct_description, correct_letter, answer = row

    letter = str(correct_letter).strip().upper()

    if letter not in ("A", "B", "C", "D"):
        raise SystemExit(f"Invalid correct option at Excel row {row_number}")

    options = [a, b, c, d]

    if not question or any(option is None for option in options):
        raise SystemExit(f"Missing question or option at Excel row {row_number}")

    questions.append({
        "id": len(questions) + 1,
        "text": str(question).strip(),
        "options": [str(option).strip() for option in options],
        "correct_option": ("A", "B", "C", "D").index(letter)
    })

if len(questions) != 150:
    raise SystemExit(f"Expected 150 questions, found {len(questions)}")

output_file.parent.mkdir(parents=True, exist_ok=True)
output_file.write_text(
    json.dumps(questions, ensure_ascii=False, indent=2),
    encoding="utf-8"
)

print("Success! 150 questions converted to data/questions.json")
