"""Signature-preserving task mapping for existing MCP/A2A specialist gateways.

This is not an A2A protocol server, signer or live specialist. The embedding
existing gateway supplies its authenticated/pinned MCP transport. Once sent,
an uncertain task is never dispatched again by this adapter. Lost in-memory
context requires accountable recovery through the native journal.
"""
from copy import deepcopy
import hashlib
import threading
import re
from btm_simulator import canonical

class SpecialistTaskAdapter:
    def __init__(self,policy,mcp_call,guardian):
        pin=getattr(mcp_call,'endpoint_identity_sha256',None)
        if not isinstance(pin,str) or not re.fullmatch('[0-9a-f]{64}',pin) or not callable(guardian):raise ValueError('Pinned authenticated MCP transport and existing Guardian hook required')
        self.policy=policy;self.call=mcp_call;self.guardian=guardian;self.tasks={};self.lock=threading.RLock()

    def dispatch(self,task):
        if set(task)!={'taskId','capabilityId','grant','signature'}:raise ValueError('Exact specialist task mapping required')
        command=task['grant']['command'];cap=self.policy.capability(command)
        if task['taskId']!=command['intentId'] or task['capabilityId']!=cap['capabilityId']:raise ValueError('Task/capability/resource join differs')
        if len(canonical(task))>16384:raise ValueError('Bounded specialist task required')
        with self.lock:
            if task['taskId'] in self.tasks:raise ValueError('Task already consumed; native readback/reconciliation only')
            if len(self.tasks)>=4096:raise ValueError('Task capacity reached; no automatic eviction')
            self.tasks[task['taskId']]={'commandSHA256':hashlib.sha256(canonical(command)).hexdigest(),'capabilityId':cap['capabilityId']}
        if self.guardian(deepcopy(task),deepcopy(cap)) is not True:raise ValueError('Guardian denied specialist task; no automatic retry')
        result=self.call('bacnet.dispatch',{'grant':deepcopy(task['grant']),'signature':task['signature']})
        if result.get('isError') is not False:raise ValueError('Native dispatch refused or uncertain; do not resend')
        value=result['structuredContent']
        if value.get('intentId')!=task['taskId'] or value.get('status')!='PENDING_BACNET_READBACK':raise ValueError('Dispatch response is not matching pending evidence')
        return {'taskId':task['taskId'],'state':'working','nativeStatus':value['status'],'domainAdmission':False}

    def complete(self,task_id):
        with self.lock:return self._complete(task_id)

    def _complete(self,task_id):
        context=self.tasks.get(task_id)
        if not context or context.get('completed'):raise ValueError('Unresolved original task context required')
        result=self.call('bacnet.readback',{'intentId':task_id})
        if result.get('isError') is not False:raise ValueError('Task remains unresolved; no false completion')
        receipt=result['structuredContent']
        if (receipt.get('status')!='ACKNOWLEDGED_BY_BACNET_READBACK' or receipt.get('intentId')!=task_id
                or receipt.get('commandSHA256')!=context['commandSHA256'] or receipt.get('capabilityId')!=context['capabilityId']):raise ValueError('Readback task/command/capability join differs')
        context['completed']=True
        return {'taskId':task_id,'state':'completed','nativeReceipt':deepcopy(receipt),'domainAdmission':False}
