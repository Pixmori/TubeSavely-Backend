from app.db.session import engine
from sqlalchemy import text
from app.core.security import verify_password, get_password_hash
import logging

# 设置日志级别
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)

def test_password():
    # 获取数据库中的用户密码哈希
    with engine.connect() as conn:
        result = conn.execute(
            text('SELECT hashed_password FROM users WHERE email = :email'),
            {'email': 'test@example.com'}
        )
        user = result.fetchone()
        if not user:
            logger.error("User not found")
            return
            
        stored_hash = user.hashed_password
        logger.info(f"Stored password hash: {stored_hash}")
        
        # 测试密码验证
        test_password = "test123"
        logger.info(f"Testing password: {test_password}")
        
        # 生成新的哈希用于比较
        new_hash = get_password_hash(test_password)
        logger.info(f"New hash for same password: {new_hash}")
        
        # 验证密码
        is_valid = verify_password(test_password, stored_hash)
        logger.info(f"Password verification result: {is_valid}")

if __name__ == "__main__":
    test_password() 