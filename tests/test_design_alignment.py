"""Design V1.3 contracts: real SQLite, API and model→MCP execution."""
import asyncio
import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from vivideo import agent, dialogue, library, storage
from vivideo.app import app
from vivideo.model_configs import database as config_database


def seed(space='learning'):
    result=[]
    for key,duration in [('a',600),('b',1500),('c',0)]:
        with storage.database(space) as db:
            vid=library.upsert_video(db,{'url':f'https://vimeo.com/{1000+ord(key)}','title':'数据库实战 '+key,'author':'示例作者'})
            folder=library.root(space)/'assets'/vid
            folder.mkdir(parents=True,exist_ok=True)
            (folder/'video.mp4').write_bytes(b'fixture')
            (folder/'cover.png').write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aS1kAAAAASUVORK5CYII='))
            db.execute("UPDATE media_assets SET state='ready',duration=?,relative_path=?,thumbnail_path=?,bytes=7 WHERE video_id=?",
                       (duration,f'assets/{vid}/video.mp4',f'assets/{vid}/cover.png',vid))
            result.append(vid)
    return result


class AlignmentModel(BaseHTTPRequestHandler):
    release=None
    entered=None

    def log_message(self,*args):pass

    def do_GET(self):
        raw=json.dumps({'data':[{'id':'fixture-model'}]}).encode()
        self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)

    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        current=max(index for index,item in enumerate(data['messages']) if item['role']=='user')
        message=json.loads(data['messages'][current]['content'])['user_message']
        results=[json.loads(item['content']) for item in data['messages'][current+1:] if item['role']=='tool']
        if not results:
            if '慢请求' in message and type(self).release is not None:
                type(self).entered.set()
                type(self).release.wait(15)
            changes={}
            if '20分钟' in message:changes['max_duration_seconds']={'state':'specified','value':1200}
            if '实战' in message:changes['style']={'state':'specified','value':'实战'}
            if '排除清单' in message:
                changes['excluded_terms']={'state':'specified','value':message.split('排除清单：',1)[1].split('、')}
            calls=[]
            if changes:calls.append(('update_current_need',{'patch':changes,'evidence':message}))
            calls += [('prepare_domain_videos',{'topic':'数据库','queries':['数据库 实战']}),
                      ('query_local_videos',{'query':'数据库','ready_only':True})]
        else:
            videos=[{'video_id':v['id'],'reason':'已核实视频时长，适合当前数据库方向。'} for result in results for v in result.get('videos',[])]
            calls=[('respond_to_user',{'text':'更偏 SQL 还是事务？' if '20分钟' in message else '可以从这条数据库实战开始。','recommendations':videos})]
        answer={'role':'assistant','content':None,'tool_calls':[{'id':uuid4().hex,'type':'function','function':{'name':name,'arguments':json.dumps(args,ensure_ascii=False)}} for name,args in calls]}
        raw=json.dumps({'choices':[{'message':answer}]}).encode()
        self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)


class DesignAlignmentTests(unittest.TestCase):
    def setUp(self):
        folder=self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ,{'VIVIDEO_DATA_DIR':folder,'VIVIDEO_LOCAL_VIDEO':'1'}))
        self.client=self.enterContext(TestClient(app))
        self.sid=storage.create_session('learning')['id']
        self.ids=seed()
        self.base='/api/spaces/learning'

    def complete(self,message,changes=None,videos=None,preparation=None):
        rid=str(uuid4())
        _,generation=storage.begin_request('learning',self.sid,rid,message,True,claim=True)
        draft={'patch':changes,'evidence':message} if changes else None
        result=storage.complete_request('learning',self.sid,rid,message,{'message':'已收到。','videos':videos or []},'memory',[],[],
            generation=generation,need_draft=draft,preparation=preparation)
        return rid,result

    def test_deltas_omitted_unknown_and_explicit_unlimited(self):
        with patch.dict(os.environ,{'VIVIDEO_LOCAL_VIDEO':'0'}):
            _,first=self.complete('20分钟以内',{'max_duration_seconds':{'state':'specified','value':1200}})
            _,second=self.complete('更偏实战',{'style':{'state':'specified','value':'实战'}})
            self.assertEqual(second['current_need']['conditions']['max_duration_seconds']['value'],1200)
            self.assertEqual(second['current_need']['version'],2)
            self.complete('时长不限',{'max_duration_seconds':{'state':'unrestricted'}})
            state=storage.get_session('learning',self.sid)['current_need']
            self.assertEqual(state['conditions']['max_duration_seconds'],{'state':'unrestricted','value':None})
            self.assertEqual(state['version'],3)
            with storage.database('learning') as db:
                self.assertEqual(db.execute('SELECT count(*) FROM need_revisions').fetchone()[0],3)
            other=storage.create_session('learning')
            self.assertEqual(other['current_need']['conditions'],{})
            self.assertEqual(first['current_need']['version'],1)

    def test_invalid_conditions_and_missing_evidence_rollback(self):
        invalid=[{'max_duration_seconds':{'state':'specified','value':True}},
                 {'max_duration_seconds':{'state':'specified','value':float('inf')}},
                 {'max_duration_seconds':{'state':'specified','value':-1}},
                 {'topic':{'state':'unrestricted','value':'SQL'}},
                 {'excluded_terms':{'state':'specified','value':'SQL'}},
                 {'unknown_field':{'state':'unknown'}}]
        for change in invalid:
            with self.subTest(change=change),self.assertRaises(ValidationError):dialogue.NeedPatch.model_validate(change)
        rid=str(uuid4());storage.begin_request('learning',self.sid,rid,'本轮用户输入',True)
        with self.assertRaises(storage.StateError):
            storage.complete_request('learning',self.sid,rid,'本轮用户输入',{'message':'reply','videos':[]},'m',[],[],
                need_draft={'patch':{'topic':{'state':'specified','value':'SQL'}},'evidence':'其他用户说的话'})
        self.assertEqual(storage.get_session('learning',self.sid)['history'],[])
        self.assertEqual(storage.get_session('learning',self.sid)['current_need']['version'],0)

    def test_hard_duration_unknown_and_exclusions_in_query_and_commit(self):
        changes={'max_duration_seconds':{'state':'specified','value':1200}}
        self.complete('20分钟以内',changes,preparation={'topic':'数据库','queries':['数据库']})
        need=storage.get_session('learning',self.sid)['current_need']['conditions']
        self.assertEqual([row['id'] for row in library.query_videos('learning','',conditions=need)],[self.ids[0]])
        items=[{'id':vid,'reason':'模型说符合条件'} for vid in self.ids]
        _,result=self.complete('实战',videos=items,preparation={'topic':'数据库','queries':['数据库 实战']})
        self.assertEqual([item['id'] for item in result['videos']],[self.ids[0]])
        excluded={**need,'excluded_terms':{'state':'specified','value':['实战']}}
        self.assertEqual(library.query_videos('learning','',conditions=excluded),[])

    def test_same_request_takeover_fences_success_and_failure(self):
        rid=str(uuid4())
        _,old=storage.begin_request('learning',self.sid,rid,'  原文\n',True,claim=True)
        with self.assertRaises(storage.StateError):storage.begin_request('learning',self.sid,rid,'不同内容',True)
        with storage.database('learning') as db:db.execute('UPDATE requests SET started=0 WHERE id=?',(rid,))
        self.assertEqual(storage.request_status('learning',self.sid,rid)['status'],'retryable')
        _,new=storage.begin_request('learning',self.sid,rid,'  原文\n',True,claim=True)
        self.assertGreater(new,old)
        other=storage.create_session('learning')['id']
        with self.assertRaises(storage.StateError):storage.complete_request('learning',other,rid,'  原文\n',{'message':'串会话','videos':[]},'m',[],[],generation=new)
        with self.assertRaises(storage.StateError):storage.complete_request('learning',self.sid,rid,'改写原文',{'message':'wrong','videos':[]},'m',[],[],generation=new)
        with self.assertRaises(storage.StateError):storage.complete_request('learning',self.sid,rid,'  原文\n',{'message':'旧回复','videos':[]},'m',[],[],generation=old)
        storage.fail_request('learning',rid,old)
        self.assertEqual(storage.request_status('learning',self.sid,rid)['status'],'pending')
        storage.complete_request('learning',self.sid,rid,'  原文\n',{'message':'新回复','videos':[]},'m',[],[],generation=new)
        replay=storage.begin_request('learning',self.sid,rid,'  原文\n',True)
        self.assertEqual(replay['message'],'新回复')
        self.assertEqual(storage.get_session('learning',self.sid)['history'][0]['content'],'  原文\n')
        other=storage.create_session('learning')['id']
        self.assertEqual(self.client.get(f'{self.base}/sessions/{other}/requests/{rid}').status_code,404)

    def test_new_request_rejects_expired_other_request(self):
        old=str(uuid4());new=str(uuid4())
        _,generation=storage.begin_request('learning',self.sid,old,'old',True,claim=True)
        with storage.database('learning') as db:db.execute('UPDATE requests SET started=0 WHERE id=?',(old,))
        storage.begin_request('learning',self.sid,new,'new',True)
        with self.assertRaises(storage.StateError):storage.complete_request('learning',self.sid,old,'old',{'message':'stale','videos':[]},'m',[],[],generation=generation)

    def test_expected_version_conflict_and_success_replay_priority(self):
        rid,result=self.complete('20分钟以内',{'max_duration_seconds':{'state':'specified','value':1200}})
        fresh=str(uuid4())
        with self.assertRaises(storage.StateError):
            storage.begin_request('learning',self.sid,fresh,'新请求',True,expected_need_version=0)
        with storage.database('learning') as db:
            self.assertIsNone(db.execute('SELECT 1 FROM requests WHERE id=?',(fresh,)).fetchone())
        replay=storage.begin_request('learning',self.sid,rid,'20分钟以内',True,expected_need_version=0)
        self.assertEqual(replay['request_id'],rid)

    def test_late_selection_rechecks_duration_and_keeps_candidate_observation(self):
        self.complete('20分钟以内',{'max_duration_seconds':{'state':'specified','value':1200}},preparation={'topic':'数据库','queries':['数据库']})
        rid,result=self.complete('实战',preparation={'topic':'数据库','queries':['数据库 实战']})
        plan_id=result['preparation']['id']
        with storage.database('learning') as db:
            db.executemany('INSERT INTO plan_candidates VALUES (?,?)',[(plan_id,vid) for vid in self.ids])
        async def choose(config,messages,tools):
            candidates=json.loads(messages[-1]['content'])['candidates']
            self.assertEqual([item['id'] for item in candidates],[self.ids[0]])
            with storage.database('learning') as db:db.execute('UPDATE media_assets SET duration=2000 WHERE video_id=?',(self.ids[0],))
            return {'tool_calls':[{'function':{'name':'select_ready_videos','arguments':json.dumps({'recommendations':[{'video_id':self.ids[0],'reason':'valid at selection'}]})}}]}
        with patch('vivideo.agent.call_model',side_effect=choose),patch('vivideo.agent.selected_config',return_value={'id':'fixture','model':'model'}):
            asyncio.run(agent.select_cached_videos('learning',plan_id))
        self.assertEqual(library.session_preparation('learning',self.sid)['turns'][-1]['videos'],[])
        evidence=dialogue.evidence('learning',self.sid,rid)
        self.assertEqual(evidence['observations'][-1]['stage'],'late_selection')
        self.assertEqual(evidence['observations'][-1]['candidates'][0]['duration_seconds'],600)

    def test_question_update_does_not_rewrite_previous_condition_revision(self):
        rid,_=self.complete('20分钟以内',{'max_duration_seconds':{'state':'specified','value':1200}},preparation={'topic':'数据库','queries':['数据库']})
        self.complete('实战',preparation={'topic':'数据库','queries':['数据库 实战']})
        self.assertEqual(storage.get_session('learning',self.sid)['current_need']['pending_question'],'')
        with storage.database('learning') as db:
            revision=db.execute('SELECT * FROM need_revisions WHERE version=1').fetchone()
            self.assertEqual(revision['request_id'],rid)
            self.assertIn('？',revision['pending_question'])

    def test_display_facts_use_model_candidate_before_concurrent_metadata_change(self):
        self.complete('领域',preparation={'topic':'数据库','queries':['数据库']})
        candidate=next(item for item in library.query_videos('learning') if item['id']==self.ids[0])
        candidate['id']=self.ids[0];candidate['title']='模型看到的标题'
        with storage.database('learning') as db:db.execute('UPDATE media_assets SET title=? WHERE video_id=?',('提交时的新标题',self.ids[0]))
        rid=str(uuid4());_,generation=storage.begin_request('learning',self.sid,rid,'实战',True,claim=True)
        result=storage.complete_request('learning',self.sid,rid,'实战',{'message':'推荐','videos':[{'id':self.ids[0],'reason':'依据原候选'}]},'m',[],[],
            generation=generation,preparation={'topic':'数据库','queries':['数据库 实战']},basis={'candidates':[candidate]})
        self.assertEqual(result['videos'][0]['title'],'模型看到的标题')

    def test_feedback_persists_clears_isolates_and_filters_selection(self):
        url=f'{self.base}/videos/{self.ids[0]}/feedback'
        for _ in range(2):self.assertEqual(self.client.put(url,json={'kind':'dislike','session_id':self.sid}).status_code,200)
        with storage.database('learning') as db:self.assertEqual(db.execute('SELECT count(*) FROM feedback_events').fetchone()[0],1)
        self.assertEqual(self.client.get(self.base+'/video-feedback').json()['items'][0]['kind'],'dislike')
        self.assertEqual(self.client.get('/api/spaces/roaming/video-feedback').json()['items'],[])
        self.complete('领域',preparation={'topic':'数据库','queries':['数据库']})
        _,result=self.complete('具体方向',videos=[{'id':self.ids[0],'reason':'reason'}],preparation={'topic':'数据库','queries':['数据库 实战']})
        self.assertEqual(result['videos'],[])
        self.assertEqual(self.client.put(url,json={'kind':None}).status_code,200)
        self.assertEqual(self.client.get(self.base+'/video-feedback').json()['items'],[])
        self.assertEqual(storage.list_traits('learning'),[])
        self.assertEqual(self.client.put('/api/spaces/roaming/videos/'+self.ids[0]+'/feedback',json={'kind':'like'}).status_code,404)

    def test_evidence_fixed_facts_hidden_cache_and_deleted_privacy(self):
        self.complete('领域',preparation={'topic':'数据库','queries':['数据库']})
        rid,result=self.complete('实战',videos=[{'id':self.ids[0],'reason':'当时的理由'}],preparation={'topic':'数据库','queries':['数据库 实战']})
        self.assertTrue(result['has_evidence'])
        original=result['videos'][0]['title']
        with storage.database('learning') as db:db.execute('UPDATE media_assets SET title=?,author=? WHERE video_id=?',('后来改名','后来作者',self.ids[0]))
        refreshed=library.session_preparation('learning',self.sid)
        self.assertEqual(refreshed['turns'][-1]['videos'][0]['title'],original)
        evidence=dialogue.evidence('learning',self.sid,rid)
        self.assertEqual(evidence['items'][0]['facts']['reason'],'当时的理由')
        with storage.database('learning') as db:db.execute("UPDATE media_assets SET state='evicted' WHERE video_id=?",(self.ids[0],))
        self.assertEqual(library.session_preparation('learning',self.sid)['turns'][-1]['videos'],[])
        self.assertEqual(dialogue.evidence('learning',self.sid,rid)['items'][0]['facts']['title'],original)
        storage.delete_session('learning',self.sid)
        self.assertEqual(self.client.get(f'{self.base}/sessions/{self.sid}/recommendations/{rid}').status_code,404)
        with storage.database('learning') as db:self.assertEqual(db.execute('SELECT count(*) FROM recommendation_items').fetchone()[0],0)

    def test_trait_edit_conflict_and_projection(self):
        trait=storage.add_trait('learning','偏实战')[0]
        url=self.base+'/traits/'+trait['id']
        response=self.client.patch(url,json={'text':'偏理论','expected_text':'偏实战'})
        self.assertEqual(response.status_code,200)
        self.assertIn('偏理论',(storage.space_root('learning')/'memory.md').read_text())
        self.assertEqual(self.client.patch(url,json={'text':'旧窗口','expected_text':'偏实战'}).status_code,409)

    def test_personalization_off_excludes_other_session_feedback(self):
        other=storage.create_session('learning')['id']
        dialogue.set_feedback('learning',self.ids[0],'like',self.sid)
        dialogue.set_feedback('learning',self.ids[1],'dislike',other)
        storage.add_trait('learning','偏理论')
        async def capture(config,messages,tools):
            context=json.loads(messages[-1]['content'])['conversation_context']
            self.assertEqual(context['confirmed_space_traits'],[])
            self.assertEqual(context['recent_video_watches'],[])
            self.assertEqual([row['video_id'] for row in context['explicit_video_feedback']],[self.ids[0]])
            return {'role':'assistant','content':'已收到。'}
        config={'id':'fixture','base_url':'http://localhost','model':'fixture-model','api_key':'test-secret'}
        with patch('vivideo.agent.selected_config',return_value=config),patch('vivideo.agent.call_model',side_effect=capture):
            asyncio.run(agent.process_turn('learning',self.sid,str(uuid4()),'继续',False))

    def test_next_turn_reuses_actual_protocol_and_drops_outdated_private_background(self):
        config={'id':'fixture','base_url':'http://localhost','model':'fixture-model','api_key':'test-secret'}
        requests=[]
        storage.add_trait('learning','仅测试使用的长期偏好')
        async def capture(config,messages,tools):
            requests.append(deepcopy(messages))
            return {'role':'assistant','content':'第'+str(len(requests))+'个实际模型输出。'}
        with patch('vivideo.agent.selected_config',return_value=config),patch('vivideo.agent.call_model',side_effect=capture):
            asyncio.run(agent.process_turn('learning',self.sid,str(uuid4()),'  第一轮\n'))
            asyncio.run(agent.process_turn('learning',self.sid,str(uuid4()),'第二轮'))
            asyncio.run(agent.process_turn('learning',self.sid,str(uuid4()),'第三轮',False))
        self.assertEqual(requests[1][:len(requests[0])],requests[0])
        self.assertEqual(requests[1][len(requests[0])],{'role':'assistant','content':'第1个实际模型输出。'})
        self.assertEqual(json.loads(requests[1][-1]['content'])['user_message'],'第二轮')
        self.assertEqual(storage.get_session('learning',self.sid)['history'][0]['content'],'  第一轮\n')
        self.assertEqual(requests[2][1],{'role':'user','content':'  第一轮\n'})
        self.assertNotIn('仅测试使用的长期偏好',json.dumps(requests[2],ensure_ascii=False))

    def test_existing_database_migrates_additively(self):
        # The old column layout remains usable by old callers and tools.
        with storage.database('learning') as db:
            for table in ('session_needs','need_revisions','request_attempts','video_feedback','feedback_events','recommendation_items','recommendation_evidence'):
                db.execute('DROP TABLE '+table)
        data=storage.get_session('learning',self.sid)
        self.assertEqual(data['current_need']['version'],0)
        self.assertEqual(len(storage.list_videos('learning')),3)
        with storage.database('learning') as db:
            self.assertEqual(len(db.execute('PRAGMA table_info(requests)').fetchall()),7)

    def test_gateway_counts_unicode_codepoints_and_keeps_original_text(self):
        seen=[]
        async def respond(payload,timeout=180):
            if payload['action']=='ping':return {'status':'ok'}
            seen.append(payload['payload']['message'])
            return {'message':'回复','videos':[]}
        with patch('vivideo.app.worker_request',side_effect=respond),patch('vivideo.app.MODE','zmq'):
            response=self.client.post('/api/chat',json={'session_id':self.sid,'message':'🙂'*4000})
            self.assertEqual(response.status_code,200)
            self.assertEqual(self.client.post('/api/chat',json={'session_id':self.sid,'message':'🙂'*4001}).status_code,422)
            text='  数据库\n原文  '
            self.assertEqual(self.client.post('/api/chat',json={'session_id':self.sid,'message':text}).status_code,200)
        self.assertEqual(seen,['🙂'*4000,text])

    def test_real_model_mcp_delta_protocol_and_feedback_background(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),AlignmentModel)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        with config_database() as db:
            db.execute('INSERT INTO model_configs VALUES (?,?,?,?,?)',('fixture','fixture',f'http://127.0.0.1:{server.server_port}/v1','fixture-model','private-key'))
            db.execute('INSERT INTO model_selections VALUES (?,?)',('learning','fixture'))
        exchanges=[]
        actual_call=agent.call_model
        async def record(config,messages,tools):
            response=await actual_call(config,messages,tools)
            exchanges.append((deepcopy(messages),deepcopy(tools),response))
            return response
        with patch('vivideo.agent.call_model',side_effect=record):
            asyncio.run(agent.process_turn('learning',self.sid,str(uuid4()),'数据库，20分钟以内'))
            last_request,last_tools,last_output=exchanges[-1]
            first_next_call=len(exchanges)
            result=asyncio.run(agent.process_turn('learning',self.sid,str(uuid4()),'更偏实战'))
        next_request,next_tools,_=exchanges[first_next_call]
        self.assertEqual(next_tools,last_tools)
        self.assertEqual(next_request[:len(last_request)+1],[*last_request,last_output])
        self.assertEqual(result['current_need']['conditions']['max_duration_seconds']['value'],1200)
        self.assertEqual(result['current_need']['conditions']['style']['value'],'实战')
        self.assertEqual([item['id'] for item in result['videos']],[self.ids[0]])
        evidence=dialogue.evidence('learning',self.sid,result['request_id'])
        self.assertEqual(evidence['context']['model']['model'],'fixture-model')
        self.assertNotIn('private-key',json.dumps(evidence))
        self.assertTrue(evidence['observations'][0]['candidates'])
        # A bounded model context must not forget older negative feedback.
        dialogue.set_feedback('learning',self.ids[0],'dislike',self.sid)
        with storage.database('learning') as db:
            for index in range(21):
                vid=f'recent-{index}'
                db.execute('INSERT INTO videos VALUES (?,?,?,?)',(vid,f'https://vimeo.com/{20000+index}','fixture',index))
                db.execute('INSERT INTO video_feedback VALUES (?,?,?,?)',(vid,'like',None,10**15+index))
        result=asyncio.run(agent.process_turn('learning',self.sid,str(uuid4()),'更偏实战'))
        self.assertEqual(result['videos'],[])
        evidence=dialogue.evidence('learning',self.sid,result['request_id'])
        self.assertIn(self.ids[0],evidence['context']['blocked_video_ids'])
        self.assertEqual(len(evidence['context']['feedback']),20)
