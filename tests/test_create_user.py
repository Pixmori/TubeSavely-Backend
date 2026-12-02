from app.db.session import engine
from sqlalchemy import text
from passlib.context import CryptContext

# Initialize password context
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Create hashed password
password = "test123"
hashed_password = pwd_context.hash(password)

# Create user
with engine.connect() as conn:
    result = conn.execute(
        text("""
            INSERT INTO users 
            (username, email, hashed_password, points, created_at, is_superuser) 
            VALUES 
            (:username, :email, :password, :points, NOW(), :is_superuser)
        """),
        {
            "username": "test",
            "email": "test@example.com",
            "password": hashed_password,
            "credits": 10,
            "is_superuser": False
        }
    )
    conn.commit()
    print("User created successfully") 