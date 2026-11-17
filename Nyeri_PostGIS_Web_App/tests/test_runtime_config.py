"""Secret-safe configuration regressions. All credentials here are synthetic test markers."""
from pathlib import Path
import os,sys,subprocess,traceback,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from app.config import Settings
MARKER='SYNTHETIC_SECRET_NOT_A_REAL_CREDENTIAL'
URI='postgresql://research_app:'+MARKER+'@example.invalid/db?sslmode=verify-full&sslrootcert=system'


def environment():
    return {'APP_MODE':'hosted','DATA_BACKEND':'postgis','REQUIRE_LOGIN':'true','NYERI_SECURE_COOKIE':'true',
            'APP_PUBLIC_URL':'https://example.invalid','DATABASE_URL':URI,'DATASET_ID':'test-snapshot'}


class ConfigurationTests(unittest.TestCase):
    def test_complete_verified_shape(self):
        with patch.dict(os.environ,environment(),clear=True):
            s=Settings.from_env()
            self.assertEqual(s.database_url,URI)
            self.assertNotIn(MARKER,repr(s))

    def test_copied_key_value_and_quotes(self):
        for value in [URI,'DATABASE_URL='+URI,'  '+URI+'  ','"'+URI+'"',"'"+URI+"'",'DATABASE_URL="'+URI+'"']:
            with self.subTest(style=value[:12]):
                env=environment();env['DATABASE_URL']=value
                with patch.dict(os.environ,env,clear=True):self.assertEqual(Settings.from_env().database_url,URI)

    def test_truncated_values_do_not_leak(self):
        for value in [MARKER+'@example.invalid/db?sslmode=verify-full','research_app:'+MARKER,'postgresql://u:'+MARKER+'@[]/db','host='+MARKER+' invalid=value']:
            with self.subTest(style=value[:8]):
                env=environment();env['DATABASE_URL']=value
                with patch.dict(os.environ,env,clear=True):
                    try:Settings.from_env()
                    except ValueError as exc:
                        output=''.join(traceback.format_exception(type(exc),exc,exc.__traceback__))
                        self.assertNotIn(MARKER,output)
                    else:self.fail('Malformed URI accepted')

    def test_local_parser_error_is_redacted(self):
        env=environment();env.update(APP_MODE='local',DATABASE_URL=MARKER+'@example.invalid/db?sslmode=verify-full')
        with patch.dict(os.environ,env,clear=True):
            try:Settings.from_env()
            except ValueError as exc:self.assertNotIn(MARKER,''.join(traceback.format_exception(type(exc),exc,exc.__traceback__)))
            else:self.fail('Malformed local connection accepted')

    def test_tls_downgrade_rejected(self):
        env=environment();env['DATABASE_URL']=URI.replace('sslmode=verify-full','sslmode=require')
        with patch.dict(os.environ,env,clear=True),self.assertRaises(ValueError):Settings.from_env()

    def test_multiline_value_is_redacted(self):
        env=environment();env['DATABASE_URL']=URI+'\n'+MARKER
        with patch.dict(os.environ,env,clear=True):
            try:Settings.from_env()
            except ValueError as exc:self.assertNotIn(MARKER,str(exc))
            else:self.fail('Multiline setting accepted')

    def test_session_integer_error_is_redacted(self):
        env=environment();env['NYERI_SESSION_SECONDS']=MARKER
        with patch.dict(os.environ,env,clear=True):
            try:Settings.from_env()
            except ValueError as exc:self.assertNotIn(MARKER,''.join(traceback.format_exception(type(exc),exc,exc.__traceback__)))
            else:self.fail('Noninteger session duration accepted')

    def test_runtime_does_not_print_bad_uri_or_traceback(self):
        env=environment();env['DATABASE_URL']=MARKER+'@example.invalid/db?sslmode=verify-full'
        result=subprocess.run([sys.executable,'-I','-B',str(ROOT/'scripts/serve_postgis.py')],env=env,cwd=ROOT,text=True,capture_output=True,timeout=20)
        self.assertEqual(result.returncode,2)
        self.assertNotIn(MARKER,result.stdout+result.stderr)
        self.assertNotIn('Traceback',result.stdout+result.stderr)

    def test_render_cannot_fall_back_to_local_mode(self):
        env=environment();env.update(APP_MODE='local',RENDER_SERVICE_ID='test-render-service')
        with patch.dict(os.environ,env,clear=True),self.assertRaises(ValueError):Settings.from_env()

    def test_postgis_cannot_disable_private_login(self):
        env=environment();env.update(APP_MODE='local',REQUIRE_LOGIN='false',CONTAINER_MODE='true')
        with patch.dict(os.environ,env,clear=True),self.assertRaises(ValueError):Settings.from_env()

    def test_factory_startup_exception_is_not_logged(self):
        import importlib.util,io
        from contextlib import redirect_stderr
        env=environment()
        with patch.dict(os.environ,env,clear=True):
            spec=importlib.util.spec_from_file_location('safe_startup',ROOT/'scripts/serve_postgis.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            with patch('app.main.create_app',side_effect=RuntimeError(MARKER)),redirect_stderr(io.StringIO()) as output:
                self.assertEqual(module.main(),1)
                self.assertNotIn(MARKER,output.getvalue())

    def test_postgis_lifespan_error_chain_is_redacted(self):
        from types import SimpleNamespace
        from fastapi.testclient import TestClient
        from app.main import create_app
        env=environment();env.update(APP_MODE='local',DATASET_ID='')
        pool=SimpleNamespace(open=lambda:None,close=lambda:None)
        with patch.dict(os.environ,env,clear=True),patch('app.pg_store.make_pool',return_value=pool),patch('app.pg_store.PgStore',side_effect=RuntimeError(MARKER)):
            try:
                with TestClient(create_app(Settings.from_env()),base_url='http://127.0.0.1'):pass
            except RuntimeError as exc:self.assertNotIn(MARKER,''.join(traceback.format_exception(type(exc),exc,exc.__traceback__)))
            else:self.fail('Startup failure was not propagated')

    def test_runtime_does_not_print_bad_port(self):
        env=environment();env['PORT']=MARKER
        result=subprocess.run([sys.executable,'-I','-B',str(ROOT/'scripts/serve_postgis.py')],env=env,cwd=ROOT,text=True,capture_output=True,timeout=20)
        self.assertEqual(result.returncode,2)
        self.assertNotIn(MARKER,result.stdout+result.stderr)


if __name__=='__main__':unittest.main(verbosity=2)
