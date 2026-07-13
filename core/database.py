import sqlite3
import os
import json
from datetime import datetime

class DatabaseManager:
    def __init__(self, db_path="ota_test.db"):
        """???????????????????"""
        self.db_path = db_path
        self._init_database()
    
    def _init_database(self):
        """初始化数据库"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # 创建测试记录表
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS test_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            test_item TEXT NOT NULL,
            dev_type TEXT NOT NULL,
            version_before TEXT,
            version_after TEXT,
            result TEXT NOT NULL,
            log TEXT,
            create_time TEXT NOT NULL
        )
        ''')
        
        # 检查并添加upgrade_time字段（如果不存在）
        try:
            cursor.execute('ALTER TABLE test_records ADD COLUMN upgrade_time REAL')
            conn.commit()
        except:
            pass
        
        # 检查并添加average_time字段（如果不存在）
        try:
            cursor.execute('ALTER TABLE test_records ADD COLUMN average_time REAL')
            conn.commit()
        except:
            pass
        
        # 创建配置表
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS config (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            com TEXT,
            baudrate INTEGER,
            bin_path TEXT
        )
        ''')
        
        # 检查并添加bin_path_b字段（如果不存在）
        try:
            cursor.execute('ALTER TABLE config ADD COLUMN bin_path_b TEXT')
            conn.commit()
        except:
            pass
        
        # 检查配置表是否为空，如果为空则插入默认配置
        cursor.execute('SELECT COUNT(*) FROM config')
        if cursor.fetchone()[0] == 0:
            cursor.execute('INSERT INTO config (com, baudrate, bin_path, bin_path_b) VALUES (?, ?, ?, ?)', 
                         ('COM1', 115200, '', ''))
        
        conn.commit()
        conn.close()
    
    def get_config(self):
        """获取配置"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT com, baudrate, bin_path, bin_path_b FROM config ORDER BY id DESC LIMIT 1')
        result = cursor.fetchone()
        conn.close()
        if result:
            return {
                'com': result[0],
                'baudrate': result[1],
                'bin_path': result[2],
                'bin_path_b': result[3]
            }
        return {'com': 'COM1', 'baudrate': 115200, 'bin_path': '', 'bin_path_b': ''}
    
    def save_config(self, com, baudrate, bin_path, bin_path_b=''):
        """保存配置"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        # 更新最新的配置
        cursor.execute('UPDATE config SET com=?, baudrate=?, bin_path=?, bin_path_b=? WHERE id=(SELECT MAX(id) FROM config)',
                     (com, baudrate, bin_path, bin_path_b))
        # 如果没有更新任何行，则插入新配置
        if cursor.rowcount == 0:
            cursor.execute('INSERT INTO config (com, baudrate, bin_path, bin_path_b) VALUES (?, ?, ?, ?)',
                         (com, baudrate, bin_path, bin_path_b))
        conn.commit()
        conn.close()
    
    def add_test_record(self, test_item, dev_type, version_before, version_after, result, log, upgrade_time=None, average_time=None):
        """添加测试记录"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        create_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        cursor.execute('''
        INSERT INTO test_records (test_item, dev_type, version_before, version_after, result, log, create_time, upgrade_time, average_time)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (test_item, dev_type, version_before, version_after, result, log, create_time, upgrade_time, average_time))
        conn.commit()
        conn.close()
    
    def get_test_records(self, limit=100):
        """获取测试记录"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM test_records ORDER BY create_time DESC LIMIT ?', (limit,))
        records = cursor.fetchall()
        conn.close()
        
        # 转换为字典列表
        result = []
        for record in records:
            result.append({
                'id': record[0],
                'test_item': record[1],
                'dev_type': record[2],
                'version_before': record[3],
                'version_after': record[4],
                'result': record[5],
                'log': record[6],
                'create_time': record[7],
                'upgrade_time': record[8] if len(record) > 8 else None,
                'average_time': record[9] if len(record) > 9 else None
            })
        return result
    
    def export_to_excel(self, file_path):
        """导出测试记录到Excel"""
        try:
            import pandas as pd
            records = self.get_test_records(limit=10000)  # 导出更多记录
            df = pd.DataFrame(records)
            df.to_excel(file_path, index=False)
            return True, "导出成功"
        except Exception as e:
            return False, f"导出失败: {str(e)}"
    
    def clear_test_records(self):
        """清空测试记录"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('DELETE FROM test_records')
        conn.commit()
        conn.close()
        return True, "测试记录已清空"
