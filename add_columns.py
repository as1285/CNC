import sqlite3

db_path = "ota_test.db"

# 连接到数据库
conn = sqlite3.connect(db_path)
cursor = conn.cursor()

# 添加upgrade_time字段
try:
    cursor.execute('ALTER TABLE test_records ADD COLUMN upgrade_time REAL')
    conn.commit()
    print("添加upgrade_time字段成功")
except Exception as e:
    print(f"添加upgrade_time字段失败: {e}")

# 添加average_time字段
try:
    cursor.execute('ALTER TABLE test_records ADD COLUMN average_time REAL')
    conn.commit()
    print("添加average_time字段成功")
except Exception as e:
    print(f"添加average_time字段失败: {e}")

# 检查表结构
print("\nTest Records Table Structure:")
cursor.execute("PRAGMA table_info(test_records)")
columns = cursor.fetchall()
for column in columns:
    print(f"Column {column[0]}: {column[1]} ({column[2]})")

# 关闭连接
conn.close()
