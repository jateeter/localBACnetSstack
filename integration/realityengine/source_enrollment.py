"""Persistent explicit Source creation/recovery scope for an owned simulation.

A matching name alone is never enrollment. Recovery requires the recorded
creation configuration, model owner/manifest binding and pinned PE identity.
The native PE's privileged Source API remains within the trusted service zone;
this does not claim a per-Source ACL against a malicious privileged operator.
"""
from contextlib import closing
from copy import deepcopy
import hashlib
import json
from btm_simulator import canonical

STATIC=('id','sensorId','name','type','origin','ttlMs','region')


def sha(value):return hashlib.sha256(canonical(value)).hexdigest()


class SourceEnrollment:
    def __init__(self,store,peer_sha256,*,create=False):
        self.store=store;self.peer=peer_sha256
        if (not isinstance(peer_sha256,str) or len(peer_sha256)!=64
                or any(c not in '0123456789abcdef' for c in peer_sha256)):
            raise ValueError('Pinned native PE identity required for Source enrollment')
        if create:
            with closing(store._connect()) as db:
                db.execute('BEGIN IMMEDIATE');store._load(db)
                db.execute('CREATE TABLE source_binding (id INTEGER PRIMARY KEY CHECK(id=1), peer TEXT NOT NULL)')
                db.execute('INSERT INTO source_binding VALUES(1,?)',(self.peer,))
                db.execute("CREATE TABLE source_enrollment (source TEXT PRIMARY KEY, config TEXT NOT NULL, sha TEXT NOT NULL, stage TEXT NOT NULL CHECK(stage IN ('PREPARED','CONFIRMED')))")
                db.commit()
        self.entries()

    def _check(self,db):
        self.store._load(db)
        if db.execute('SELECT peer FROM source_binding WHERE id=1').fetchone()!=(self.peer,):
            raise ValueError('Enrolled native PE identity differs; owner review required')

    def entries(self):
        with closing(self.store._connect()) as db:
            db.execute('BEGIN');self._check(db)
            result={}
            for ident,raw,checksum,stage in db.execute('SELECT source,config,sha,stage FROM source_enrollment'):
                value=json.loads(raw)
                if value['id']!=ident or sha(value)!=checksum:raise ValueError('Source enrollment integrity differs')
                result[ident]={'config':value,'stage':stage}
            db.commit();return result

    def configuration(self,source):
        value=deepcopy(source)
        value['name']=value['name']+':owner:'+self.store.owner_id
        return value

    def prepare(self,source):
        with closing(self.store._connect()) as db:
            db.execute('BEGIN IMMEDIATE');self._check(db)
            row=db.execute('SELECT config,sha FROM source_enrollment WHERE source=?',(source['id'],)).fetchone()
            if row:
                if row!=(canonical(source).decode(),sha(source)):raise ValueError('Existing Source creation scope differs')
            else:
                db.execute("INSERT INTO source_enrollment VALUES(?,?,?,'PREPARED')",(source['id'],canonical(source).decode(),sha(source)))
            db.commit()

    def authorize_recovery(self,source,actual):
        row=self.entries().get(source['id'])
        if (row is None or row['config']!=source
                or any(actual.get(key)!=source[key] for key in STATIC)):
            raise ValueError('Unenrolled or changed Source cannot be recovered')

    def confirm(self,source,actual):
        self.authorize_recovery(source,actual)
        if actual.get('active') is not False:raise ValueError('Recovered Source must be inactive until new observations')
        with closing(self.store._connect()) as db:
            db.execute('BEGIN IMMEDIATE');self._check(db)
            db.execute("UPDATE source_enrollment SET stage='CONFIRMED' WHERE source=?",(source['id'],));db.commit()
