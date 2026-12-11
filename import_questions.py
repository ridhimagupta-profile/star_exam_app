import json
import os
from pathlib import Path
import mysql.connector

path = Path(__file__).parent / "data" / "questions.json"
questions = json.loads(path.read_text(encoding="utf-8"))
if len(questions) != 150:
    raise SystemExit("Question bank must contain exactly 150 questions.")
ids = {q.get("id") for q in questions}
if ids != set(range(1,151)):
    raise SystemExit("Question IDs must be unique integers from 1 to 150.")

for q in questions:
    if len(q.get("options", [])) != 4:
        raise SystemExit(f"Question {q['id']} must have exactly four options.")
    correct = q.get("correct_option")
    if correct not in (0,1,2,3):
        raise SystemExit(f"Question {q['id']} needs correct_option 0, 1, 2 or 3 before automatic grading can be enabled.")

con = mysql.connector.connect(
    host=os.environ.get("MYSQL_HOST","127.0.0.1"),
    port=int(os.environ.get("MYSQL_PORT","3306")),
    user=os.environ["MYSQL_USER"],
    password=os.environ["MYSQL_PASSWORD"],
    database=os.environ["MYSQL_DATABASE"],
)
try:
    cur = con.cursor()
    for q in questions:
        cur.execute("""
            INSERT INTO questions (id,question_text,option_a,option_b,option_c,option_d,correct_option)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE question_text=VALUES(question_text),
              option_a=VALUES(option_a),option_b=VALUES(option_b),
              option_c=VALUES(option_c),option_d=VALUES(option_d),
              correct_option=VALUES(correct_option)
        """, (q["id"],q["text"],*q["options"],q["correct_option"]))
    con.commit()
finally:
    con.close()
print("Imported 150 questions and answer keys.")
