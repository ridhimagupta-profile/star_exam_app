import argparse
import getpass
import os
import mysql.connector
from werkzeug.security import generate_password_hash

def connect():
    return mysql.connector.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.environ["MYSQL_DATABASE"],
    )

parser = argparse.ArgumentParser(description="Create a student or administrator account.")
parser.add_argument("role", choices=["student", "admin"])
args = parser.parse_args()
email = input("Email: ").strip().lower()
name = input("Student name: ").strip() if args.role == "student" else None
password = getpass.getpass("Password: ")
if len(password) < 12:
    raise SystemExit("Use a password with at least 12 characters.")
con = connect()
try:
    cur = con.cursor()
    if args.role == "student":
        cur.execute("INSERT INTO students (name,email,password_hash) VALUES (%s,%s,%s)",
                    (name,email,generate_password_hash(password)))
    else:
        cur.execute("INSERT INTO administrators (email,password_hash) VALUES (%s,%s)",
                    (email,generate_password_hash(password)))
    con.commit()
    print(f"Created {args.role} account for {email}.")
except mysql.connector.IntegrityError:
    con.rollback()
    raise SystemExit("That email address already exists.")
finally:
    con.close()
