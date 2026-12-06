#!/usr/bin/env python3
"""Read-only universe discovery/probe contract; never start unreviewed BACnet demos."""
import argparse
import hashlib
import http.client
import json
from pathlib import Path
import ssl
import subprocess
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[2]
VERSION='2025-11-25'
LIMIT=1024*1024


def validate_url(value):
    p=urlsplit(value)
    if p.scheme!='https' or not p.hostname or p.username or p.password or p.fragment or p.query:
        raise ValueError('Explicit HTTPS MCP endpoint without credentials/query/fragment required')
    if p.port==0:raise ValueError('Nonzero endpoint port required')
    return p


def describe():
    data=json.loads((ROOT/'integration/realityengine/provider.json').read_text())
    data['sourceCommit']=subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip()
    data['providerContractSHA256']=hashlib.sha256((ROOT/'integration/realityengine/provider.json').read_bytes()).hexdigest()
    data['repositoryPath']=str(ROOT)
    return data


def rpc_response(response, expected):
    mime=response.getheader('Content-Type','').split(';')[0].strip()
    raw=response.read(LIMIT+1)
    if len(raw)>LIMIT:raise ValueError('MCP response exceeds bound')
    if response.status!=200:raise ValueError('MCP request failed: HTTP '+str(response.status))
    if mime=='application/json':objects=[json.loads(raw)]
    elif mime=='text/event-stream':
        objects=[]
        for event in raw.decode().replace('\r\n','\n').split('\n\n'):
            data='\n'.join(line[5:].lstrip(' ') for line in event.splitlines() if line.startswith('data:'))
            if data:objects.append(json.loads(data))
    else:raise ValueError('Unsupported MCP response content type')
    matches=[o for o in objects if o.get('id')==expected and 'method' not in o]
    if len(matches)!=1 or matches[0].get('jsonrpc')!='2.0' or 'error' in matches[0]:
        raise ValueError('Missing, ambiguous or failed correlated MCP response')
    return matches[0]['result']


def probe(url,ca,cert,key):
    p=validate_url(url)
    context=ssl.create_default_context(cafile=str(ca))
    context.minimum_version=ssl.TLSVersion.TLSv1_3;context.maximum_version=ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(str(cert),str(key))
    conn=http.client.HTTPSConnection(p.hostname,p.port or 443,context=context,timeout=8)
    session=None;tls={};path=p.path or '/mcp'
    def send(body,expected=None):
        nonlocal session,tls
        conn.connect()
        tls={'version':conn.sock.version(),'cipher':conn.sock.cipher()[0],
             'peerCertificateSHA256':hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()}
        headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
        if body['method']!='initialize':headers['MCP-Protocol-Version']=VERSION
        if session:headers['Mcp-Session-Id']=session
        conn.request('POST',path,body=json.dumps(body),headers=headers)
        response=conn.getresponse()
        new_session=response.getheader('Mcp-Session-Id')
        if new_session:
            if not 1<=len(new_session)<=256 or any(not 33<=ord(c)<=126 for c in new_session):raise ValueError('Invalid MCP session identifier')
            if session and new_session!=session:raise ValueError('MCP session changed unexpectedly')
            session=new_session
        if expected is None:
            raw=response.read(LIMIT+1)
            if response.status!=202 or raw:raise ValueError('Initialized notification must receive empty 202')
            result=None
        else:result=rpc_response(response,expected)
        conn.close();return result
    try:
        info=send({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':VERSION,'capabilities':{},'clientInfo':{'name':'realityengine-bacnet-universe-probe','version':'0.0.4'}}},1)
        if info.get('protocolVersion')!=VERSION or 'tools' not in info.get('capabilities',{}):raise ValueError('Required MCP version/tools capability unavailable')
        server=info.get('serverInfo',{})
        if not server.get('name') or not server.get('version'):raise ValueError('Explicit specialist name/version required')
        send({'jsonrpc':'2.0','method':'notifications/initialized'})
        tools=[];cursor=None;seen=set()
        for _ in range(16):
            result=send({'jsonrpc':'2.0','id':2,'method':'tools/list','params':({'cursor':cursor} if cursor else {})},2)
            tools.extend(result['tools'])
            if len(tools)>256:raise ValueError('Tool inventory exceeds bound')
            cursor=result.get('nextCursor')
            if not cursor:break
            if not isinstance(cursor,str) or cursor in seen or len(cursor)>4096:raise ValueError('Invalid/repeated MCP pagination cursor')
            seen.add(cursor)
        else:raise ValueError('Tool pagination exceeds bound')
        names=[t['name'] for t in tools]
        if not names or len(set(names))!=len(names):raise ValueError('Empty/duplicate specialist tools')
        return {**describe(),'state':'CONNECTED_NOT_BACNET_QUALIFIED','serverUrl':url,'serverInfo':server,
                'protocolVersion':VERSION,'toolNames':names,'toolsSHA256':hashlib.sha256(json.dumps(tools,sort_keys=True).encode()).hexdigest(),
                'tls':tls,'toolCallsExecuted':0,'nativeBACnetVerified':False,'fsgimCoverageVerified':False}
    finally:
        conn.close()
        if session:
            # Only the probe-created session. Never stop an external stack.
            try:
                conn.request('DELETE',path,headers={'Mcp-Session-Id':session,'MCP-Protocol-Version':VERSION})
                response=conn.getresponse();response.read(LIMIT+1)
            finally:conn.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['describe','probe'])
    p.add_argument('--url');p.add_argument('--ca',type=Path);p.add_argument('--cert',type=Path);p.add_argument('--key',type=Path)
    a=p.parse_args()
    if a.command=='describe':result=describe()
    else:
        if not all([a.url,a.ca,a.cert,a.key]):p.error('probe requires --url --ca --cert --key')
        result=probe(a.url,a.ca,a.cert,a.key)
    print(json.dumps(result,indent=2))
