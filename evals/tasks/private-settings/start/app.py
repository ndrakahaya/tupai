import os

DATABASE_URL = os.environ["DATABASE_URL"]
MAIL_PASSWORD = os.environ["MAIL_PASSWORD"]
PORT = int(os.environ.get("PORT", "8000"))


def main():
    print(f"listening on {PORT}")
