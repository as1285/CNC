from core.database import DatabaseManager

db = DatabaseManager()
records = db.get_test_records()

print('Total records:', len(records))
print('Records with upgrade_time:')
for record in records:
    if record['upgrade_time']:
        print(f'ID: {record["id"]}, Test Item: {record["test_item"]}, Upgrade Time: {record["upgrade_time"]}')
    else:
        print(f'ID: {record["id"]}, Test Item: {record["test_item"]}, Upgrade Time: None')
