"""Atomic immutable reports owned by the lab, readable without gold or engine."""
from contextlib import contextmanager
import copy
import json
from datetime import datetime,timezone
from pathlib import Path
import re
import sqlite3
import uuid
from lab.features.evaluation.dataset import packed,sha256


APPLICATION_ID=0x4b414556
SCHEMA_VERSION=1


class ReportStore:
    def __init__(self,directory):
        self.path=Path(directory)/'evaluation.sqlite3'
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with self.connection() as db:
                db.execute('BEGIN IMMEDIATE')
                version=db.execute('PRAGMA user_version').fetchone()[0]
                identity=db.execute('PRAGMA application_id').fetchone()[0]
                tables=db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                if not version and not identity and not tables:
                    db.execute('CREATE TABLE reports(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,experiment_id TEXT NOT NULL,report_json TEXT NOT NULL)')
                    db.execute('CREATE INDEX reports_experiment ON reports(experiment_id,created_at)')
                    db.execute('PRAGMA application_id='+str(APPLICATION_ID));db.execute('PRAGMA user_version='+str(SCHEMA_VERSION))
                elif version!=SCHEMA_VERSION or identity!=APPLICATION_ID:
                    raise ValueError('Файл отчётов принадлежит другой программе или более новой схеме.')
        except OSError:
            raise ValueError('Не удалось открыть хранилище отчётов лаборатории.') from None

    @contextmanager
    def connection(self):
        db=None
        try:
            db=sqlite3.connect(self.path,timeout=30)
            with db:yield db
        except sqlite3.Error:
            raise ValueError('Не удалось прочитать или сохранить отчёт лаборатории.') from None
        finally:
            if db is not None:db.close()

    @staticmethod
    def identifier(value):
        if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{32}',value):raise ValueError('Неверный идентификатор отчёта.')
        return value

    def save(self,report):
        value=copy.deepcopy(report)
        value.setdefault('report_id',uuid.uuid4().hex)
        value.setdefault('created_at',datetime.now(timezone.utc).isoformat(timespec='microseconds'))
        self.identifier(value['report_id'])
        if not value.get('experiment_id') or not value.get('session_id') or not isinstance(value['created_at'],str):
            raise ValueError('В отчёте отсутствует опыт, сеанс или время создания.')
        previous_hash=value.pop('report_sha256',None);actual=sha256(packed(value).encode())
        if previous_hash is not None and previous_hash!=actual:raise ValueError('Содержимое неизменяемого отчёта изменено.')
        value['report_sha256']=actual;encoded=packed(value)
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            previous=db.execute('SELECT report_json FROM reports WHERE id=?',(value['report_id'],)).fetchone()
            if previous:
                if previous[0]!=encoded:raise ValueError('Содержимое неизменяемого отчёта изменено.')
            else:db.execute('INSERT INTO reports VALUES(?,?,?,?)',(value['report_id'],value['created_at'],value['experiment_id'],encoded))
        return value

    def get(self,report_id):
        self.identifier(report_id)
        with self.connection() as db:row=db.execute('SELECT report_json FROM reports WHERE id=?',(report_id,)).fetchone()
        if row is None:raise ValueError('Отчёт не найден.')
        return self.decode(row[0])

    @staticmethod
    def decode(encoded):
        try:
            value=json.loads(encoded);expected=value.pop('report_sha256')
            if sha256(packed(value).encode())!=expected:raise ValueError('Контрольная сумма отчёта не совпала.')
            value['report_sha256']=expected
            return value
        except (KeyError,TypeError,json.JSONDecodeError):
            raise ValueError('Не удалось проверить сохранённый отчёт.') from None

    def list(self,experiment_id=None):
        sql='SELECT report_json FROM reports';args=()
        if experiment_id is not None:
            if not isinstance(experiment_id,str) or not experiment_id:raise ValueError('Неверный идентификатор опыта.')
            sql+=' WHERE experiment_id=?';args=(experiment_id,)
        sql+=' ORDER BY created_at DESC,id DESC'
        with self.connection() as db:rows=db.execute(sql,args).fetchall()
        return dict(items=[self.decode(row[0]) for row in rows],next_cursor=None)
