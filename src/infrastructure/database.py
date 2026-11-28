import os, time, hashlib, uuid, math
from datetime import datetime, timedelta

import psycopg
from psycopg.rows import dict_row

ROLES = ("Агроном", "Агроскаут", "Инженер-механизатор", "Аналитик", "Государственное / экологическое ведомство")

def password_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def connection_settings():
    """Параметры подключения к PostgreSQL. Значения по умолчанию совпадают с docker-compose.yml,
    поэтому для обычного запуска ничего настраивать не нужно."""
    return {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": os.getenv("DB_PORT", "5432"),
        "dbname": os.getenv("DB_NAME", "plant_monitoring"),
        "user": os.getenv("DB_USER", "plant_user"),
        "password": os.getenv("DB_PASSWORD", "plant_pass"),
    }

SCHEMA = [
    "CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,name TEXT NOT NULL,email TEXT UNIQUE NOT NULL,password_hash TEXT NOT NULL,role TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS fields(id TEXT PRIMARY KEY,coordinates TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS sensors(id TEXT PRIMARY KEY,type TEXT NOT NULL,coordinates TEXT,status TEXT NOT NULL,field_id TEXT NOT NULL REFERENCES fields(id),battery DOUBLE PRECISION NOT NULL DEFAULT 100,last_fault TEXT)",
    "CREATE TABLE IF NOT EXISTS sensor_readings(id TEXT PRIMARY KEY,type TEXT NOT NULL,value DOUBLE PRECISION NOT NULL,reading_time TEXT NOT NULL,sensor_id TEXT NOT NULL REFERENCES sensors(id))",
    "CREATE TABLE IF NOT EXISTS problem_areas(id TEXT PRIMARY KEY,problem_type TEXT NOT NULL,coordinates TEXT,status TEXT NOT NULL,field_id TEXT NOT NULL REFERENCES fields(id))",
    "CREATE TABLE IF NOT EXISTS inspections(id TEXT PRIMARY KEY,timestamp TEXT NOT NULL,coordinates TEXT,description TEXT,photo_report TEXT,field_id TEXT NOT NULL REFERENCES fields(id),inspector_id TEXT NOT NULL REFERENCES users(id),problem_area_id TEXT REFERENCES problem_areas(id))",
    "CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,task_type TEXT NOT NULL,status TEXT NOT NULL,deadline TEXT,agronomist_id TEXT NOT NULL REFERENCES users(id),problem_area_id TEXT REFERENCES problem_areas(id))",
    "CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY,period TEXT NOT NULL,content TEXT NOT NULL,author_id TEXT NOT NULL REFERENCES users(id),field_ids TEXT,created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp())",
    "CREATE TABLE IF NOT EXISTS equipment_events(id TEXT PRIMARY KEY,sensor_id TEXT NOT NULL REFERENCES sensors(id),event_type TEXT NOT NULL,description TEXT NOT NULL,created_at TEXT NOT NULL,status TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS repair_orders(id TEXT PRIMARY KEY,sensor_id TEXT NOT NULL REFERENCES sensors(id),created_at TEXT NOT NULL,status TEXT NOT NULL,description TEXT)",
    "CREATE TABLE IF NOT EXISTS machinery(id TEXT PRIMARY KEY,name TEXT NOT NULL,type TEXT NOT NULL,gps TEXT,status TEXT,fuel DOUBLE PRECISION)",
    "CREATE TABLE IF NOT EXISTS equipment_integrations(sensor_id TEXT NOT NULL REFERENCES sensors(id),machinery_id TEXT NOT NULL REFERENCES machinery(id),linked_at TEXT NOT NULL,PRIMARY KEY(sensor_id,machinery_id))",
    "CREATE INDEX IF NOT EXISTS idx_readings_sensor_time ON sensor_readings(sensor_id,reading_time)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)",
]

class Database:
    """Подключение к PostgreSQL (контейнер Docker). Слой репозиториев скрывает от остального кода, где хранятся данные."""
    def __init__(self, dsn=None, retries=20):
        self.settings = connection_settings()
        self.connection = self._connect(dsn, retries)
        self.initialize(); self.seed_demo_data()
    def _connect(self, dsn, retries):
        last_error = None
        for _ in range(retries):  # контейнер после запуска может стартовать несколько секунд
            try:
                kwargs = {"conninfo": dsn} if dsn else self.settings
                return psycopg.connect(**kwargs, row_factory=dict_row, autocommit=True, connect_timeout=5)
            except psycopg.OperationalError as error:
                last_error = error; time.sleep(1)
        s = self.settings
        raise RuntimeError(
            f"Не удалось подключиться к PostgreSQL ({s['host']}:{s['port']}, база {s['dbname']}).\n"
            "Запущен ли контейнер? Выполните в папке проекта: docker compose up -d\n"
            f"Подробности: {last_error}") from last_error
    @staticmethod
    def _adapt(sql):
        # В репозиториях параметры записаны как ?, а psycopg ожидает %s
        return sql.replace("%", "%%").replace("?", "%s")
    def execute(self, sql, params=()):
        return self.connection.execute(self._adapt(sql), tuple(params))
    def query(self, sql, params=()):
        return self.connection.execute(self._adapt(sql), tuple(params)).fetchall()
    def initialize(self):
        for statement in SCHEMA:
            self.connection.execute(statement)
    def seed_demo_data(self):
        demos=[("Демо-агроном","agronomist@example.com","Агроном"),("Демо-агроскаут","scout@example.com","Агроскаут"),("Демо-инженер","engineer@example.com","Инженер-механизатор"),("Демо-аналитик","analyst@example.com","Аналитик"),("Демо-ведомство","agency@example.com","Государственное / экологическое ведомство")]
        # Keep demo credentials deterministic even when an older database already exists.
        # INSERT OR IGNORE alone left stale password hashes in databases created by earlier builds.
        for name,email,role in demos:
            existing = self.query("SELECT id FROM users WHERE lower(email)=lower(?)", (email,))
            if existing:
                self.execute("UPDATE users SET name=?, password_hash=?, role=? WHERE lower(email)=lower(?)",
                             (name, password_hash("demo123"), role, email))
            else:
                self.execute("INSERT INTO users VALUES(?,?,?,?,?)",(str(uuid.uuid4()),name,email,password_hash("demo123"),role))
        if not self.query("SELECT id FROM fields LIMIT 1"):
            self.execute("INSERT INTO fields VALUES(?,?)",("FIELD-01","55.7512, 37.6184")); self.execute("INSERT INTO fields VALUES(?,?)",("FIELD-02","55.7612, 37.6284"))
            self.execute("INSERT INTO sensors(id,type,coordinates,status,field_id,battery) VALUES(?,?,?,?,?,?)",("S-001","Влажность почвы","55.7512, 37.6184","Работает","FIELD-01",82)); self.execute("INSERT INTO sensors(id,type,coordinates,status,field_id,battery) VALUES(?,?,?,?,?,?)",("S-002","Температура","55.7612, 37.6284","Требует проверки","FIELD-02",16))
            now=datetime.now()
            for sid,typ,val in [("S-001","Влажность почвы",62),("S-002","Температура",31.2)]: self.execute("INSERT INTO sensor_readings VALUES(?,?,?,?,?)",(str(uuid.uuid4()),typ,val,now.isoformat(timespec="minutes"),sid))
            self.execute("INSERT INTO problem_areas VALUES(?,?,?,?,?)",("P-001","Низкая влажность","55.7512, 37.6184","Открыта","FIELD-01")); self.execute("INSERT INTO problem_areas VALUES(?,?,?,?,?)",("P-002","Повышенная температура","55.7612, 37.6284","На проверке","FIELD-02"))
            agr=self.query("SELECT id FROM users WHERE role=? LIMIT 1",("Агроном",))[0]["id"]
            self.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?)",("T-001","Полив","Новое",(now+timedelta(days=1)).date().isoformat(),agr,"P-001")); self.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?)",("T-002","Проверка участка","В работе",(now+timedelta(days=2)).date().isoformat(),agr,"P-002"))
        if not self.query("SELECT id FROM machinery LIMIT 1"):
            self.execute("INSERT INTO machinery VALUES(?,?,?,?,?,?)",("TR-001","Трактор №1","Трактор","55.7512, 37.6184","На линии",76))
            self.execute("INSERT INTO machinery VALUES(?,?,?,?,?,?)",("TR-002","Комбайн №2","Комбайн","55.7612, 37.6284","На обслуживании",18))
        self._ensure_demo_reading_history()
    def _ensure_demo_reading_history(self):
        """Provide a small dated history so the agronomist's trend chart is useful on first run."""
        sensors = self.query("SELECT id,type FROM sensors ORDER BY id")
        now = datetime.now().replace(second=0, microsecond=0)
        for sensor in sensors:
            count = self.query("SELECT COUNT(*) AS n FROM sensor_readings WHERE sensor_id=?", (sensor['id'],))[0]['n']
            if count >= 7:
                continue
            for days_ago in range(13, -1, -1):
                stamp = (now - timedelta(days=days_ago)).isoformat(timespec="minutes")
                exists = self.query("SELECT id FROM sensor_readings WHERE sensor_id=? AND reading_time=?", (sensor['id'], stamp))
                if exists:
                    continue
                wave = math.sin((13-days_ago) * 0.72)
                if "влаж" in sensor['type'].lower():
                    value = round(48 + (13-days_ago)*1.05 + wave*3.2, 1)
                elif "температур" in sensor['type'].lower():
                    value = round(27.5 + wave*2.4 + (13-days_ago)*0.12, 1)
                else:
                    value = round(50 + wave*4, 1)
                self.execute("INSERT INTO sensor_readings VALUES(?,?,?,?,?)",
                             (str(uuid.uuid4()), sensor['type'], value, stamp, sensor['id']))
    def close(self): self.connection.close()
