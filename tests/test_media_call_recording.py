"""Real media handlers retain the exact request and parsed HTTP output, including bytes."""
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from contextlib import ExitStack

from apis.model import app as models
from apis.model.providers import Answer
from tests.test_model_allowances import Database


class MediaRecordTest(Database):
    async def test_seven_media_kinds_keep_payload_and_parsed_reply(self):
        route='fixture/provider/model'
        config={'images': {'routes':{route:{'path':'/image'}},'sizes':['small']},
            'videos':{'routes':{route:{'path':'/video','takes':'words'}},'timeout_s':5,'review_frames':1},
            'voice':{'models':['model'],'categories':[],'also':[],'timeout_s':5}}
        for kind in ['image','video','look','transcript']:
            await self.owner.execute("INSERT INTO models.pointers(being,side,kind,route,fallbacks,set_by,reason) VALUES ('prime','inside',$1,$2,ARRAY[]::text[],'fixture','test')",kind,route)
        binary=b'fixture media bytes'
        body={'data':binary,'content_type':'fixture/media','width':1,'height':1,'seed':1,'flagged':False,
              'billable_units':1,'characters_billed':7,'text':'fixture returned text',
              'previews':[{'generated_voice_id':'p','audio_base_64':base64.b64encode(binary).decode()}]}
        state=SimpleNamespace(pool=self.pool,http=None,provider_keys={},provider_timeout_s=5,
            callers=SimpleNamespace(verify=lambda *args:('prime','inside')))
        media={'content_type':'fixture/media','data_b64':base64.b64encode(binary).decode()}
        cases=[('image',models.make_image,{'prompt':'private input'}),
               ('video',models.make_video,{'prompt':'private input'}),
               ('look',models.analyze,{'kind':'look','media':media,'prompt':'private input'}),
               ('transcript',models.analyze,{'kind':'transcript','media':media,'prompt':'private input'}),
               ('speech',models.make_speech,{'text':'private input','voice':'fixture','model':'model'}),
               ('sound',models.make_sound,{'text':'private input'}),
               ('voice',models.design_voice,{'description':'private input'})]
        with ExitStack() as stack:
            stack.enter_context(patch.object(models.runtime_config,'installation',return_value=config))
            for name in ['image','video','look','transcribe']:
                # Analysis output is already parsed JSON, while synthesis carries bytes until HTTP encoding.
                reply={k:v for k,v in body.items() if k!='data'} if name in ('look','transcribe') else body
                stack.enter_context(patch.object(models,name,AsyncMock(return_value=Answer(route,reply,1))))
            for name in ['speech','sound','design_voice']:
                stack.enter_context(patch.object(models.providers,name,AsyncMock(return_value=Answer(route,body,1))))
            stack.enter_context(patch.object(models.providers,'voices',AsyncMock(return_value=[{'voice':'fixture'}])))
            stack.enter_context(patch.object(models.providers,'account',AsyncMock(return_value={'fixture':True})))
            stack.enter_context(patch.object(models,'_frames',AsyncMock(return_value=(1,[],(1,1),False))))
            for kind,handler,payload in cases:
                with self.subTest(kind=kind):
                    request=SimpleNamespace(app=SimpleNamespace(state=state),headers={},method='POST',
                        url=SimpleNamespace(path='/'+kind,query=''),body=AsyncMock(return_value=json.dumps(payload).encode()))
                    response=await handler(request)
                    assert response.status_code==200, response.body
                    result=json.loads(response.body)
                    saved=json.loads(await self.owner.fetchval('SELECT reply FROM models.call_replies WHERE call_id=$1',result['call_id']))
                    assert saved==result
                    words=json.loads(await self.owner.fetchval('SELECT t.content FROM models.call_parts p JOIN models.text_parts t USING(sha256) WHERE p.call_id=$1',result['call_id']))
                    assert words['content']==payload
                    if kind in ('image','video','speech','sound'):
                        assert base64.b64decode(saved['data_b64'])==binary

            # Stopped installation envelope refuses media dispatch cleanly with 402
            await models.envelope.stop(self.owner, operation='test-stop', actor='owner', surface='test', reason='cap')
            stopped_req=SimpleNamespace(app=SimpleNamespace(state=state),headers={},method='POST',
                url=SimpleNamespace(path='/image',query=''),body=AsyncMock(return_value=json.dumps({'prompt':'blocked'}).encode()))
            stopped_resp=await models.make_image(stopped_req)
            assert stopped_resp.status_code==402
            assert json.loads(stopped_resp.body)['refused']=='allowance'
