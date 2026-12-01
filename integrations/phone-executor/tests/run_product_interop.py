"""Opt-in real Relay+PG+CLI interop, isolated random schema. No Pixel/production actions."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'services/phone-relay'),str(ROOT/'integrations/phone-executor/scripts')]
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import uvicorn
from monica_relay.auth_v2 import ProductKeys
from monica_relay.product_db import ProductStore
from monica_relay.db import Database
from monica_relay.app import create_app
import rsa_auth


def main():
    config=Path(os.environ.get('MONICA_RELAY_TEST_CONFIG',ROOT/'artifacts/phone-relay/dev/infra.json'))
    base=json.loads(config.read_text())['database_url']
    schema='relay_skill_'+uuid.uuid4().hex
    work=ROOT/'artifacts/phone-executor-auth-tests'/schema
    work.mkdir(parents=True)
    server=None;thread=None
    with psycopg.connect(base) as connection:connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    try:
        url=make_conninfo(base,options='-c search_path='+schema)
        sock=socket.socket();sock.bind(('127.0.0.1',0));origin='http://127.0.0.1:'+str(sock.getsockname()[1])
        keys=ProductKeys(work/'server-private',initialize=True)
        db=Database(url,work/'artifacts');db.migrate();store=ProductStore(db,keys,origin)
        setup=store.initialize('owner')
        cookie,_=store.setup({'setup_token':setup['setup_token'],'username':'test-owner','password':'SyntheticOnlyPassphrase123'})
        user=store.session(cookie)
        db.bootstrap('owner','isolated-slot',['com.tencent.mm','com.monica.agent'],['device.read','screen.read','events.read','ui.control'])
        invite=store.invite(user,'agent',{'name':'CLI integration test','device_ids':['isolated-slot'],'mode':'read'})
        invitation=work/'agent-invitation.json';rsa_auth.private_write(invitation,rsa_auth.json_bytes({'connection_code':invite['connection_code']}))
        app=create_app(url,work/'artifacts',enforce_tls=False,product_config={'product_mode':True,'public_base_url':origin,'product_private_dir':str(work/'server-private')})
        server=uvicorn.Server(uvicorn.Config(app,log_level='critical',access_log=False))
        thread=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
        until=time.monotonic()+10
        while not server.started:
            if time.monotonic()>until:raise RuntimeError('Test Relay did not start')
            time.sleep(.05)
        env=dict(os.environ);env['MONICA_STATE_DIR']=str(work/'agent-private')
        env.pop('MONICA_RELAY_CA_FILE',None);env.pop('MONICA_DEVICE_ID',None)
        env['MONICA_RELAY_DIRECT']='1'
        script=Path(os.environ.get('MONICA_SKILL_SCRIPT',ROOT/'integrations/phone-executor/scripts/phone.py'))
        def cli(*args):
            result=subprocess.run([sys.executable,str(script),*args],env=env,capture_output=True)
            if result.returncode:raise RuntimeError('Real Skill CLI '+args[0]+' failed: '+result.stderr.decode('utf8',errors='replace'))
            return json.loads(result.stdout)
        registered=cli('init','--invitation-file',str(invitation),'--allow-insecure-http')
        status=cli('status');devices=cli('devices');caps=cli('--device','isolated-slot','capabilities')
        assert registered['registered'] and status['authentication']=='monica.auth.v2'
        assert [d['device_id'] for d in devices['devices']]==['isolated-slot']
        assert caps['commands']==[] and caps['online'] is False
        summary={'real_relay':True,'real_postgresql':True,'real_cli_process':True,'rsa_registration':True,'signed_devices_status_capabilities':True,'phone_actions':False,'offline_device_commands':[]}
        print(json.dumps(summary))
    finally:
        if server:
            server.should_exit=True
            if thread:thread.join(10)
        assert schema.startswith('relay_skill_') and len(schema)==44
        with psycopg.connect(base) as connection:connection.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        assert work.resolve().parent== (ROOT/'artifacts/phone-executor-auth-tests').resolve()
        shutil.rmtree(work)


if __name__=='__main__':main()
