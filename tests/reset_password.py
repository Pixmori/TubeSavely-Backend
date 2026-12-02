from sqlalchemy.orm import Session
from app.core.security import get_password_hash
from app.db.session import SessionLocal
from app.models.user import User

def reset_password():
    db = SessionLocal()
    try:
        # 查找测试用户
        user = db.query(User).filter(User.email == 'test@example.com').first()
        if not user:
            print('User not found')
            return
        
        # 重置密码
        new_password = 'testpass123'
        user.hashed_password = get_password_hash(new_password)
        db.commit()
        print('Password reset successfully')
    except Exception as e:
        print(f'Error: {e}')
        db.rollback()
    finally:
        db.close()

if __name__ == '__main__':
    reset_password()