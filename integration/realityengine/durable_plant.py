"""Private source-bound simulated plant journal; effects publish only after commit.

This is software simulation state, not a physical distributed transaction or
protection against a privileged owner replacing both state and trusted bindings.
"""
from contextlib import closing
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import time
import threading
import uuid
from btm_simulator import Plant,canonical
from provisioning import validate_manifest,manifest_sha256

MODEL_SHA=hashlib.sha256((Path(__file__).parent/'btm_simulator.py').read_bytes()+(Path(__file__).parent/'asset_models.py').read_bytes()+Path(__file__).read_bytes()).hexdigest()
DECIMALS=('import_kwh','export_kwh','grid_kw')
MAX_STATE=1048576


def state_value(plant):
    value=deepcopy(plant.__dict__)
    for name in DECIMALS:value[name]=str(value[name])
    value['receipts']={}
    return value


def restore(value):
    plant=Plant(value['profile'])
    if set(value)!=set(plant.__dict__) or value['receipts']!={}:
        raise ValueError('Stored simulated model schema differs')
    for name in DECIMALS:
        value[name]=Decimal(value[name])
        if not value[name].is_finite():raise ValueError('Nonfinite stored simulation value')
    if set(value['assets'])!=set(plant.assets):raise ValueError('Stored simulated asset identities differ')
    for name,asset in value['assets'].items():
        if (asset['id']!=name or asset['kind']!=plant.assets[name]['kind']
                or not isinstance(asset['state'],dict)):
            raise ValueError('Stored model asset identity differs')
    plant.__dict__.update(value)
    return plant


def private_file(path):
    info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.getuid()
            or info.st_mode&0o077):raise ValueError('Private regular simulation store required')


class _SerializedConnection(sqlite3.Connection):
    """Hold this store object's local lock until explicit connection close.

    This serializes local transactions, without replay, SQLite busy retries or
    relaxing inter-process ownership. All existing callers use closing().
    """
    def close(self):
        try:super().close()
        finally:
            lock=getattr(self,'_owner_lock',None)
            if lock is not None:self._owner_lock=None;lock.release()


class DurablePlant:
    def __init__(self,directory,manifest,owner_id,*,create=False,clock_ms=None):
        self.manifest=validate_manifest(manifest)
        self.owner_id=str(uuid.UUID(owner_id));self.manifest_sha=manifest_sha256(self.manifest)
        self._db_lock=threading.RLock()
        self._initializing=create
        self.root=Path(directory).absolute();self.clock_ms=clock_ms or (lambda:int(time.time()*1000))
        if self.root.is_symlink():raise ValueError('Simulation state cannot be a symlink')
        if create:self.root.mkdir(mode=0o700,parents=False,exist_ok=False)
        self.root=self.root.resolve(strict=True);info=self.root.stat()
        if (info.st_uid!=os.getuid() or info.st_mode&0o077
                or any((p/'.git').exists() for p in [self.root,*self.root.parents])):
            raise ValueError('Private out-of-repository simulation state required')
        self.path=self.root/'plant.sqlite3'
        if create:
            fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
            plant=Plant(self.manifest['plant']);raw=canonical(state_value(plant)).decode()
            with closing(self._connect()) as db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('CREATE TABLE binding (id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT, manifest TEXT, model TEXT, high_water INTEGER)')
                db.execute('INSERT INTO binding VALUES(1,?,?,?,?)',(self.owner_id,self.manifest_sha,MODEL_SHA,self._now()))
                db.execute('CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER, value TEXT, sha TEXT)')
                db.execute('INSERT INTO state VALUES(1,0,?,?)',(raw,hashlib.sha256(raw.encode()).hexdigest()))
                db.execute('CREATE TABLE applied (intent TEXT PRIMARY KEY, command TEXT NOT NULL, sha TEXT NOT NULL, receipt TEXT NOT NULL, receipt_sha TEXT NOT NULL, revision INTEGER NOT NULL, applied_utc_ms INTEGER NOT NULL)')
                db.commit()
        self._initializing=False
        private_file(self.path);self.observe()

    def _now(self):
        value=self.clock_ms()
        if type(value) is not int or value<0:raise ValueError('Valid UTC clock required')
        return value

    def _connect(self):
        private_file(self.path)
        self._db_lock.acquire()
        try:db=sqlite3.connect(self.path.as_uri()+'?mode=rw',uri=True,isolation_level=None,timeout=0,factory=_SerializedConnection)
        except BaseException:
            self._db_lock.release();raise
        db._owner_lock=self._db_lock
        try:
            # Setting journal_mode on every read takes an unnecessary write
            # lock and prevents independent device readers from coexisting.
            if db.execute('PRAGMA journal_mode').fetchone()[0]!='wal':
                if not self._initializing:raise ValueError('Existing simulation journal mode changed')
                db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=FULL')
            return db
        except BaseException:
            db.close();raise

    def _load(self,db):
        binding=db.execute('SELECT owner,manifest,model,high_water FROM binding WHERE id=1').fetchone()
        now=self._now()
        if (not binding or binding[:3]!=(self.owner_id,self.manifest_sha,MODEL_SHA)
                or now<binding[3]):raise ValueError('Simulation owner/source binding or UTC high-water differs')
        row=db.execute('SELECT revision,value,sha FROM state WHERE id=1').fetchone()
        if (not row or len(row[1])>MAX_STATE or hashlib.sha256(row[1].encode()).hexdigest()!=row[2]):
            raise ValueError('Simulated state integrity differs')
        plant=restore(json.loads(row[1]))
        if plant.profile!=self.manifest['plant']:raise ValueError('Stored plant profile differs')
        return plant,row[0],now

    def _save(self,db,plant,revision,now):
        raw=canonical(state_value(plant)).decode()
        if len(raw)>MAX_STATE:raise ValueError('Simulated state capacity exceeded')
        db.execute('UPDATE state SET revision=?,value=?,sha=? WHERE id=1',(revision,raw,hashlib.sha256(raw.encode()).hexdigest()))
        db.execute('UPDATE binding SET high_water=? WHERE id=1',(now,))

    def observe(self):
        with closing(self._connect()) as db:
            db.execute('BEGIN');plant,revision,now=self._load(db)
            snapshot=plant.snapshot();snapshot['stateRevision']=revision
            db.commit();return snapshot

    @property
    def profile(self):return deepcopy(self.manifest['plant'])

    def step(self,dt_ms,irradiance='1'):
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE');plant,revision,now=self._load(db)
            snapshot=plant.step(dt_ms,irradiance)
            self._save(db,plant,revision+1,now);db.commit()
            return {**snapshot,'stateRevision':revision+1}

    def dispatch(self,command,mac,key,now_ms):
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE');plant,revision,now=self._load(db)
            if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner_resolution'").fetchone()
                    and db.execute('SELECT 1 FROM owner_resolution WHERE intent=?',(command.get('intentId'),)).fetchone()):
                raise ValueError('Owner-abandoned intent permanently fenced; no redispatch')
            row=db.execute('SELECT command,sha,receipt,receipt_sha,revision,applied_utc_ms FROM applied WHERE intent=?',(command.get('intentId'),)).fetchone()
            if row:
                if (hashlib.sha256(row[0].encode()).hexdigest()!=row[1]
                        or hashlib.sha256(row[2].encode()).hexdigest()!=row[3]):raise ValueError('Applied-command integrity differs')
                plant.receipts[command['intentId']]=json.loads(row[2])
            receipt=plant.dispatch(command,mac,key,now_ms)
            if row:
                db.commit();return receipt
            raw=canonical(command).decode();sha=hashlib.sha256(raw.encode()).hexdigest()
            receipt_raw=canonical(receipt).decode()
            db.execute('INSERT INTO applied VALUES(?,?,?,?,?,?,?)',(command['intentId'],raw,sha,receipt_raw,hashlib.sha256(receipt_raw.encode()).hexdigest(),revision+1,now))
            self._save(db,plant,revision+1,now)
            db.commit();return receipt

    def applied_receipt(self,intent_id):
        with closing(self._connect()) as db:
            db.execute('BEGIN');self._load(db)
            row=db.execute('SELECT command,sha,receipt,receipt_sha,revision,applied_utc_ms FROM applied WHERE intent=?',(intent_id,)).fetchone()
            if row is None:db.commit();return None
            if (hashlib.sha256(row[0].encode()).hexdigest()!=row[1]
                        or hashlib.sha256(row[2].encode()).hexdigest()!=row[3]):raise ValueError('Applied-command integrity differs')
            receipt=json.loads(row[2])
            if receipt.get('commandSHA256')!=row[1] or receipt.get('intentId')!=intent_id:
                raise ValueError('Applied-command receipt differs')
            db.commit();return {'command':json.loads(row[0]),'receipt':receipt,'stateRevision':row[4],'appliedAtUtcMs':row[5]}

    def inject_trip(self,asset_id,tripped):
        if type(tripped) is not bool:raise ValueError('Explicit simulated protection state required')
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE');plant,revision,now=self._load(db)
            asset=plant.assets.get(asset_id)
            if not asset or asset['kind']!='protection':raise ValueError('Simulated protection identity required')
            asset['state']['tripped']=tripped;plant.step(1)
            self._save(db,plant,revision+1,now);db.commit()
