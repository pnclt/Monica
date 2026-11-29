#!/usr/bin/env python3
"""Real TLS/PostgreSQL relay acceptance with TWO EXPLICITLY SIMULATED devices.

Never drives a real phone. Uses the server-local admin CLI only to provision isolated
test identities; all claims, authentication, events, leases and receipts use network APIs.
Run with services/phone-relay/.venv/Scripts/python.exe.
"""
import argparse
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import time
import uuid

import websockets

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('relay_client',ROOT/'integrations/phone-executor/scripts/phone.py')
client_module=importlib.util.module_from_spec(spec);spec.loader.exec_module(client_module)
PROTOCOL='monica.executor.v1'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=ROOT/'artifacts/phone-relay/dev/infra.json')
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=False)
    config=json.loads(args.config.read_text(encoding='utf8'));base=config['base_url'];ca=config['ca_file']
    env=dict(os.environ,PYTHONPATH=str(ROOT/'services/phone-relay'))
    suffix=uuid.uuid4().hex[:10];fixtures=[]
    for index in range(2):
        path=args.out/('device%d-secrets.json'%index)
        command=[sys.executable,'-m','monica_relay','--config',str(args.config),'bootstrap','--account','net_account_%d_%s'%(index,suffix),'--device','net_device_%d_%s'%(index,suffix),'--packages','com.monica.agent,com.android.shell','--out',str(path)]
        if index==0:command+=['--agent-capabilities','device.read,events.read,screen.read']
        subprocess.run(command,env=env,cwd=str(ROOT),check=True,stdout=subprocess.DEVNULL)
        value=json.loads(path.read_text(encoding='utf8'))
        agent=client_module.Client(base,value['agent_key'],value['device_id'],ca_file=ca,direct=True)
        install=str(uuid.uuid4())
        claim=agent.request('POST','/v1/enrollment/claim',{'protocol':PROTOCOL,'pairing_code':value['pairing_code'],'install_id':install,'device_name':'SIMULATED_NETWORK_TEST'})
        token=agent.request('POST','/v1/device/token',{'protocol':PROTOCOL,'device_id':value['device_id'],'device_credential':claim['device_credential']})
        fixtures.append({'agent':agent,'device_id':value['device_id'],'install':install,'access':token['access_token']})

    async def test():
        ready=[asyncio.Event(),asyncio.Event()];received=[asyncio.Event(),asyncio.Event()];stop=asyncio.Event();evidence=[{},{}]
        context=ssl.create_default_context(cafile=ca)
        async def fake_device(index):
            fixture=fixtures[index]
            async with websockets.connect(base.replace('https://','wss://',1)+'/v1/device/connect',ssl=context,additional_headers={'Authorization':'Bearer '+fixture['access']},proxy=None,max_size=1048576) as ws:
                hello=json.loads(await ws.recv());assert hello['type']=='hello' and hello['device_id']==fixture['device_id']
                generation=hello['connection_generation']
                await ws.send(json.dumps({'type':'capabilities','protocol':PROTOCOL,'commands':['capture','observe','tap'],'permissions':{'simulated':True},'install_id':fixture['install'],'execution_epoch':1}))
                event_id=str(uuid.uuid4())
                await ws.send(json.dumps({'type':'events','protocol':PROTOCOL,'install_id':fixture['install'],'events':[{'event_id':event_id,'local_seq':1,'raw':{'event':'notification_posted','package':'com.android.shell','text':'SIMULATED_NETWORK_EVENT'}}]}))
                while not stop.is_set():
                    try:message=json.loads(await asyncio.wait_for(ws.recv(),timeout=.5))
                    except asyncio.TimeoutError:continue
                    kind=message.get('type')
                    if kind=='events_ack':
                        assert message['acked_seq']==1;ready[index].set()
                    elif kind=='ping':await ws.send(json.dumps({'type':'pong','nonce':message['nonce'],'device_time_ms':int(time.time()*1000)}))
                    elif kind=='command':
                        cmd=message['command'];lease=message['lease'];evidence[index]['received_monotonic']=time.monotonic();received[index].set()
                        # Both channels must receive before either simulated primitive is completed.
                        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in received)),timeout=10)
                        await asyncio.sleep(.25)
                        receipt={'type':'receipt','protocol':PROTOCOL,'connection_generation':generation,'command_id':cmd['command_id'],'session_id':lease['session_id'],'fence':lease['fence'],'receipt_seq':1,'execution_status':'executed','result':{'simulated':True,'test_index':index},'error':None,'device_time_ms':int(time.time()*1000)}
                        await ws.send(json.dumps(receipt));evidence[index]['completed_monotonic']=time.monotonic()
                    elif kind in ('lease_updated','lease_revoked','cancel'):pass
                    else:raise AssertionError('Unexpected relay message: '+str(kind))

        tasks=[asyncio.create_task(fake_device(i)) for i in range(2)]
        try:
            await asyncio.wait_for(asyncio.gather(*(event.wait() for event in ready)),timeout=15)
            for f in fixtures:
                events=await asyncio.to_thread(f['agent'].events);assert len(events['events'])==1
            lease=[];commands=[]
            for index,f in enumerate(fixtures):
                l=await asyncio.to_thread(f['agent'].acquire_lease,'simultaneous-test','com.monica.agent');lease.append(l)
                commands.append(client_module.build_command(f['device_id'],l,'capture',{}))
            # Server-side denial, deliberately bypassing local client's capability filter.
            forbidden=client_module.build_command(fixtures[0]['device_id'],lease[0],'tap',{'x':.5,'y':.5},{'frame':{'frame_id':str(uuid.uuid4()),'sha256':'a'*64,'width':1080,'height':2400,'package':'com.monica.agent','captured_at_ms':int(time.time()*1000)},'execution_epoch':1})
            try:await asyncio.to_thread(fixtures[0]['agent'].request,'POST',fixtures[0]['agent'].path('/commands'),forbidden)
            except client_module.RelayError as error:assert error.status==403
            else:raise AssertionError('Reader UI command was accepted')
            try:await asyncio.to_thread(fixtures[0]['agent'].request,'GET','/v1/devices/'+fixtures[1]['device_id']+'/capabilities')
            except client_module.RelayError as error:assert error.status==404
            else:raise AssertionError('Cross-account device leaked')
            await asyncio.gather(*(asyncio.to_thread(f['agent'].submit,c) for f,c in zip(fixtures,commands)))
            receipts=await asyncio.gather(*(asyncio.to_thread(f['agent'].wait,c['command_id'],15,.1) for f,c in zip(fixtures,commands)))
            assert all(r['execution_status']=='executed' and r['result']['simulated'] for r in receipts)
            overlap=max(e['received_monotonic'] for e in evidence)<min(e['completed_monotonic'] for e in evidence);assert overlap
            for f,l in zip(fixtures,lease):await asyncio.to_thread(f['agent'].release_lease,l['lease_id'])
            return {'source':'real_TLS_and_PostgreSQL_with_explicit_simulated_devices','devices':[f['device_id'] for f in fixtures],'event_upload_ack_verified':True,'reader_ui_denied':True,'cross_account_denied':True,'device_execution_windows_overlap':overlap,'receipts':receipts,'timing':evidence,'real_phone_control_tested':False}
        finally:
            stop.set();await asyncio.gather(*tasks,return_exceptions=True)

    result=asyncio.run(test());(args.out/'summary.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps({key:value for key,value in result.items() if key not in ('receipts','timing')},indent=2))


if __name__=='__main__':main()
