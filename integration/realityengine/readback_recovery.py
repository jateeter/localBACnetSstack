"""Persistent trusted readback context, reusing the domain's intent fence.

Recovery inspects an actual committed model receipt and acquires a new
observation. It never invokes dispatch or infers success from a PENDING marker.
The injected intent factory is the existing CommandIntentStore integration.
"""
from contextlib import closing
from copy import deepcopy
import hashlib
import hmac
import json
from pathlib import Path
import re
import time
from btm_simulator import canonical,signature
from source_control import ReadbackControl


def sha(value): return hashlib.sha256(canonical(value)).hexdigest()


def policy_sha():
    root=Path(__file__).parent
    return hashlib.sha256((root/'source_control.py').read_bytes()+(root/'readback_recovery.py').read_bytes()+(root/'durable_plant.py').read_bytes()+(root/'capability_policy.py').read_bytes()).hexdigest()


class RecoveryJournal:
    def __init__(self,store,intent_factory,*,create=False):
        self.store=store;self.factory=intent_factory;self.root=store.root/'control-intents'
        if create:
            self.root.mkdir(mode=0o700,exist_ok=False)
            with closing(store._connect()) as db:
                db.execute('BEGIN IMMEDIATE');store._load(db)
                db.execute('CREATE TABLE control_binding (id INTEGER PRIMARY KEY CHECK(id=1), policy TEXT NOT NULL)')
                db.execute('INSERT INTO control_binding VALUES(1,?)',(policy_sha(),))
                db.execute("CREATE TABLE readback (intent TEXT PRIMARY KEY, scope TEXT NOT NULL, context TEXT NOT NULL, context_sha TEXT NOT NULL, evidence TEXT, evidence_sha TEXT, phase TEXT NOT NULL CHECK(phase IN ('PENDING','ACKNOWLEDGED')))")
                db.execute('CREATE TABLE owner_resolution (intent TEXT PRIMARY KEY, value TEXT NOT NULL, sha TEXT NOT NULL)')
                db.commit()
        if self.root.is_symlink() or self.root.resolve(strict=True).parent!=store.root:
            raise ValueError('Existing owned intent directory required')
        self.rows()

    def _check(self,db):
        self.store._load(db)
        if db.execute('SELECT policy FROM control_binding WHERE id=1').fetchone()!=(policy_sha(),):
            raise ValueError('Readback decision source changed; owner migration required')

    def rows(self):
        with closing(self.store._connect()) as db:
            db.execute('BEGIN');self._check(db)
            rows=db.execute('SELECT intent,scope,context,context_sha,evidence,evidence_sha,phase FROM readback ORDER BY rowid').fetchall()
            result=[]
            for row in rows:
                context=json.loads(row[2]);evidence=None if row[4] is None else json.loads(row[4])
                if (sha(context)!=row[3] or (evidence is not None and sha(evidence)!=row[5])
                        or context['grant']['command']['intentId']!=row[0]):
                    raise ValueError('Readback context integrity differs')
                resolution=db.execute('SELECT value,sha FROM owner_resolution WHERE intent=?',(row[0],)).fetchone()
                if resolution:
                    value=json.loads(resolution[0])
                    if (sha(value)!=resolution[1] or value['decision']['intentId']!=row[0]
                            or value['decision']['contextSHA256']!=row[3]
                            or value['decision']['ownerId']!=self.store.owner_id
                            or row[6]!='PENDING' or evidence is not None):
                        raise ValueError('Owner resolution integrity differs')
                result.append({'intentId':row[0],'scope':row[1],'context':context,'evidence':evidence,
                               'evidenceSHA256':row[5],'phase':'ABANDONED_UNAPPLIED' if resolution else row[6],
                               'resolutionSHA256':resolution[1] if resolution else None})
            db.commit();return result

    def lookup(self,intent_id):
        return next((r for r in self.rows() if r['intentId']==intent_id),None)

    def ledger_for(self,row):
        folder=self.root/hashlib.sha256(row['intentId'].encode()).hexdigest()
        return self.factory(folder,row['scope'])

    def prepare(self,grant,observation,expected):
        intent=grant['command']['intentId']
        if not isinstance(intent,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}',intent):
            raise ValueError('Bounded logical intent identity required')
        scope=sha({'owner':self.store.owner_id,'manifest':self.store.manifest_sha,'intent':intent})
        context={'grant':deepcopy(grant),'observation':deepcopy(observation),'expected':deepcopy(expected)}
        if len(canonical(context))>65536:raise ValueError('Readback context capacity exceeded')
        with closing(self.store._connect()) as db:
            db.execute('BEGIN IMMEDIATE');self._check(db)
            if db.execute('SELECT 1 FROM readback WHERE intent=?',(intent,)).fetchone():
                raise ValueError('Intent identity already consumed; no replay')
            if db.execute('SELECT COUNT(*) FROM readback').fetchone()[0]>=4096:
                raise ValueError('Readback context capacity exceeded; no automatic eviction')
            if db.execute("SELECT COUNT(*) FROM readback r WHERE phase='PENDING' AND NOT EXISTS (SELECT 1 FROM owner_resolution o WHERE o.intent=r.intent)").fetchone()[0]:
                raise ValueError('Existing pending intent requires reconciliation')
            db.execute("INSERT INTO readback VALUES(?,?,?,?,NULL,NULL,'PENDING')",(intent,scope,canonical(context).decode(),sha(context)))
            db.commit()
        return self.lookup(intent)

    def record_readback(self,intent_id,receipt):
        with closing(self.store._connect()) as db:
            db.execute('BEGIN IMMEDIATE');self._check(db)
            row=db.execute('SELECT phase FROM readback WHERE intent=?',(intent_id,)).fetchone()
            if row!=('PENDING',) or db.execute('SELECT 1 FROM owner_resolution WHERE intent=?',(intent_id,)).fetchone():raise ValueError('No pending unresolved readback context')
            if receipt['intentId']!=intent_id:raise ValueError('Readback intent differs')
            db.execute('UPDATE readback SET evidence=?,evidence_sha=? WHERE intent=?',
                       (canonical(receipt).decode(),sha(receipt),intent_id));db.commit()

    def finalize(self,intent_id):
        row=self.lookup(intent_id)
        if row is None or row['phase']=='ABANDONED_UNAPPLIED':raise ValueError('Unresolved readback context required')
        ledger=self.ledger_for(row);actual=ledger.inspect()
        if (not actual or actual['state']!='ACKNOWLEDGED' or row['evidence'] is None
                or actual['receiptSHA256']!=row['evidenceSHA256']
                or ledger.command()!=row['context']['grant']):
            raise ValueError('Matching actual intent ACK and observation evidence required')
        with closing(self.store._connect()) as db:
            db.execute('BEGIN IMMEDIATE');self._check(db)
            db.execute("UPDATE readback SET phase='ACKNOWLEDGED' WHERE intent=?",(intent_id,));db.commit()
        return self.lookup(intent_id)


    def reconciliation_snapshot(self,intent_id):
        """Inspect only; supplies an exact non-actuating owner-decision target."""
        row=self.lookup(intent_id)
        if not row or row['phase']!='PENDING':raise ValueError('Unresolved pending intent required')
        folder=self.root/hashlib.sha256(intent_id.encode()).hexdigest()
        if folder.is_symlink():raise ValueError('Intent directory cannot be a symlink')
        ledger_state='NOT_CREATED'
        if folder.exists():
            ledger=self.ledger_for(row);actual=ledger.inspect()
            if not actual or actual['state']!='PENDING' or ledger.command()!=row['context']['grant']:
                raise ValueError('Actual intent is not the original pending grant')
            ledger_state='PENDING'
        with closing(self.store._connect()) as db:
            db.execute('BEGIN');self._check(db)
            if db.execute('SELECT 1 FROM applied WHERE intent=?',(intent_id,)).fetchone():
                raise ValueError('Applied effect must use readback recovery, never abandonment')
            applied=db.execute('SELECT intent,sha,receipt_sha FROM applied ORDER BY intent').fetchall()
            result={'kind':'OWNER_ABANDON_UNAPPLIED','ownerId':self.store.owner_id,
                    'manifestSHA256':self.store.manifest_sha,'intentId':intent_id,
                    'contextSHA256':sha(row['context']),'expectedLedgerState':ledger_state,
                    'expectedAppliedSetSHA256':sha(applied)}
            db.commit();return result

    def abandon_unapplied(self,decision,mac,authority_key,peer_sha256):
        """Explicit owner resolution, not retry, ACK or permission restoration.

        The resolution and applied-effect absence check share the model database
        transaction. DurablePlant fences this intent against any later dispatch.
        Original context and the consumed intent ledger are never erased.
        """
        fields={'kind','ownerId','manifestSHA256','intentId','contextSHA256',
                'expectedLedgerState','expectedAppliedSetSHA256','peerSHA256',
                'issuedAtMs','expiresAtMs','reason'}
        if (not isinstance(decision,dict) or set(decision)!=fields
                or not isinstance(authority_key,bytes) or len(authority_key)<32
                or not isinstance(mac,str) or not hmac.compare_digest(signature(decision,authority_key),mac)
                or decision['peerSHA256']!=peer_sha256
                or not isinstance(decision['reason'],str) or not 1<=len(decision['reason'])<=1024
                or any(type(decision[k]) is not int for k in ['issuedAtMs','expiresAtMs'])):
            raise ValueError('Exact independently signed owner resolution required')
        expected=self.reconciliation_snapshot(decision['intentId'])
        if any(decision[k]!=v for k,v in expected.items()):raise ValueError('Owner resolution target differs')
        with closing(self.store._connect()) as db:
            db.execute('BEGIN IMMEDIATE');self._check(db);now=self.store._now()
            if not decision['issuedAtMs']<=now<decision['expiresAtMs'] or not 0<decision['expiresAtMs']-decision['issuedAtMs']<=60000:
                raise ValueError('Owner resolution clock/deadline rejected')
            row=db.execute('SELECT context,context_sha,phase,evidence FROM readback WHERE intent=?',(decision['intentId'],)).fetchone()
            applied=db.execute('SELECT intent,sha,receipt_sha FROM applied ORDER BY intent').fetchall()
            if (not row or sha(json.loads(row[0]))!=row[1] or row[1]!=decision['contextSHA256']
                    or row[2]!='PENDING' or row[3] is not None
                    or sha(applied)!=decision['expectedAppliedSetSHA256']
                    or db.execute('SELECT 1 FROM applied WHERE intent=?',(decision['intentId'],)).fetchone()):
                raise ValueError('Resolution state changed; no automatic retry')
            value={'decision':deepcopy(decision),'signature':mac,'resolvedAtMs':now,
                   'status':'ABANDONED_UNAPPLIED_NOT_ACKNOWLEDGED','effectReapplied':False}
            db.execute('INSERT INTO owner_resolution VALUES(?,?,?)',
                       (decision['intentId'],canonical(value).decode(),sha(value)))
            db.commit()
        return self.lookup(decision['intentId'])


class _Ledger:
    def __init__(self,journal):self.journal=journal;self.value=None
    def reserve(self,grant):
        row=self.journal.lookup(grant['command']['intentId'])
        if row is None or row['context']['grant']!=grant:raise ValueError('Prepared exact grant required')
        path=self.journal.root/hashlib.sha256(row['intentId'].encode()).hexdigest()
        self.value=self.journal.factory.create(path,row['scope']);self.value.reserve(grant)
    def inspect(self):return self.value.inspect()
    def command(self):return self.value.command()
    def acknowledge(self,grant,receipt):self.value.acknowledge(grant,receipt)


class _Recorder:
    def __init__(self,journal):self.journal=journal;self.intent=None
    def prepare(self,grant,observation,expected):
        self.journal.prepare(grant,observation,expected);self.intent=grant['command']['intentId']
    def record_readback(self,receipt):self.journal.record_readback(self.intent,receipt)
    def acknowledged(self):self.journal.finalize(self.intent)


class RecoverableControl:
    def __init__(self,bridge,plant,plant_lock,publish,journal,authority_key,actuator_key,
                 peer_sha256,battery_source,pcc_source,policy=None):
        self.bridge=bridge;self.plant=plant;self.plant_lock=plant_lock;self.journal=journal;self.boot=time.monotonic()
        self.arguments=(bridge,plant,plant_lock,publish,None,authority_key,actuator_key,
                        plant.profile['runId'],peer_sha256,battery_source,pcc_source)
        self.policy=policy
        self.sessions={};self.reconciliation_errors={};self.reconcile_saved_acknowledgements()

    def describe_capabilities(self):
        if self.policy is not None:return self.policy.describe()
        return {'profile':'STORAGE_LEGACY','capabilities':[{'assetId':'battery','operation':'dispatch_kw'}],'domainAdmission':False}

    def reconcile_saved_acknowledgements(self):
        for row in self.journal.rows():
            if row['phase']=='PENDING':
                try:
                    ledger=self.journal.ledger_for(row)
                    if ledger.inspect() and ledger.inspect()['state']=='ACKNOWLEDGED':self.journal.finalize(row['intentId'])
                except (FileNotFoundError,ValueError):
                    self.reconciliation_errors[row['intentId']]='MISSING_OR_UNVERIFIED_INTENT_REQUIRES_OWNER_RECONCILIATION'

    def dispatch(self,arguments,peer_sha256):
        with self.bridge.lock,self.plant_lock:
            return self._dispatch(arguments,peer_sha256)

    def _dispatch(self,arguments,peer_sha256):
        self.reconcile_saved_acknowledgements()
        ledger=_Ledger(self.journal);recorder=_Recorder(self.journal)
        args=list(self.arguments);args[4]=ledger
        control=ReadbackControl(*args,recovery=recorder,policy=self.policy)
        try:
            result=control.dispatch(arguments,peer_sha256)
        except BaseException:
            if recorder.intent is not None:self.sessions[recorder.intent]=control
            raise
        self.sessions[result['intentId']]=control
        return result

    def prepare_readback(self,intent_id):
        with self.bridge.lock,self.plant_lock:
            return self._prepare_readback(intent_id)

    def _prepare_readback(self,intent_id):
        row=self.journal.lookup(intent_id)
        if not row or row['phase']!='PENDING':raise ValueError('No pending original intent')
        control=self.sessions.get(intent_id)
        if control is not None and control.pending is not None:return
        ledger=self.journal.ledger_for(row)
        if ledger.inspect()['state']!='PENDING' or ledger.command()!=row['context']['grant']:
            raise ValueError('Actual pending ledger differs; manual reconciliation required')
        command=row['context']['grant']['command'];applied=self.plant.applied_receipt(intent_id)
        if not applied or applied['command']!=command:
            raise ValueError('No matching committed simulated actuation; never automatically resubmit')
        args=list(self.arguments);args[4]=ledger
        recorder=_Recorder(self.journal);recorder.intent=intent_id
        control=ReadbackControl(*args,recovery=recorder,policy=self.policy)
        original=row['context']['observation']
        age=max(0,int(time.time()*1000)-applied['appliedAtUtcMs'])/1000
        control.pending={'status':'PENDING_BACNET_READBACK','intentId':intent_id,
                         'commandSHA256':applied['receipt']['commandSHA256'],'synthetic':True,
                         'afterSequence':original['sequence'] if original['collectorEpoch']==self.bridge.epoch else 0,
                         'appliedMonotonic':max(self.boot,time.monotonic()-age),
                         'expected':deepcopy(row['context']['expected'])}
        self.sessions[intent_id]=control

    def confirm(self,intent_id):
        with self.bridge.lock,self.plant_lock:
            return self._confirm(intent_id)

    def _confirm(self,intent_id):
        row=self.journal.lookup(intent_id)
        if not row or row['phase']!='PENDING':raise ValueError('No unresolved original intent')
        if intent_id not in self.sessions:self.prepare_readback(intent_id)
        return self.sessions[intent_id].confirm(intent_id)


    def abandon_unapplied(self,arguments,peer_sha256):
        with self.bridge.lock,self.plant_lock:
            if set(arguments)!={'decision','signature'} or peer_sha256!=self.arguments[8]:
                raise ValueError('Pinned owner reconciliation peer required')
            row=self.journal.abandon_unapplied(arguments['decision'],arguments['signature'],
                                               self.arguments[5],peer_sha256)
            self.sessions.pop(row['intentId'],None)
            self.reconciliation_errors.pop(row['intentId'],None)
            return {'intentId':row['intentId'],'status':row['phase'],
                    'resolutionSHA256':row['resolutionSHA256'],'effectReapplied':False,
                    'acknowledged':False,'domainAdmission':False}
