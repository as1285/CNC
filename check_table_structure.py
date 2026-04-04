import sqlite3

db_path = "ota_test.db"

# 连接到数据库
conn = sqlite3.connect(db_path)
cursor = conn.cursor()

# 检查表结构
print("Test Records Table Structure:")
cursor.execute("PRAGMA table_info(test_records)")
columns = cursor.fetchall()
for column in columns:
    print(f"Column {column[0]}: {column[1]} ({column[2]})")

# 检查数据
print("\nTest Records Data:")
cursor.execute("SELECT id, test_item, upgrade_time, average_time FROM test_records ORDER BY id DESC LIMIT 10")
records = cursor.fetchall()
for record in records:
    print(f"ID: {record[0]}, Test Item: {record[1]}, Upgrade Time: {record[2]}, Average Time: {record[3]}")

# 关闭连接
conn.close()
