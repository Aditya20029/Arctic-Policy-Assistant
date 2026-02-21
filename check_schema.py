import sqlite3
conn = sqlite3.connect('data/curated.db')
cursor = conn.cursor()
cursor.execute('SELECT sql FROM sqlite_master WHERE type="table" AND name="sources"')
result = cursor.fetchone()
if result:
    print(result[0])
else:
    print('Table sources not found')
