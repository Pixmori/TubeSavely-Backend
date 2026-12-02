from app.db.session import engine
from sqlalchemy import text

def check_users():
    with engine.connect() as conn:
        result = conn.execute(
            text('SELECT id, username, email, hashed_password FROM users')
        )
        for row in result:
            print(f"ID: {row.id}, Username: {row.username}, Email: {row.email}, Password: {row.hashed_password[:20]}...")

if __name__ == "__main__":
    check_users() 