import unittest
from types import SimpleNamespace
from lab.application import Application
class HistoryDispatchTests(unittest.TestCase):
    def test_delete_forwards_the_scope_without_guessing_missing_selectors(self):
        app=object.__new__(Application)
        app.engine=SimpleNamespace(history_delete=lambda args:args)
        for args in ({},{"session_id":"a"*32},{"all_closed":True}):
            self.assertEqual(app.dispatch("history/delete",args),args)

    def test_thin_app_delegates_history_to_client_methods(self):
        app=object.__new__(Application)
        for action,name in [('artifacts','history_artifacts'),('trace','history_trace'),('list','history_list'),('session','history_session'),('utterance','history_utterance')]:
            seen=[]
            app.engine=SimpleNamespace(**{name:lambda *args:seen.append(args) or {'ok':True}})
            with self.subTest(action=action):
                self.assertEqual(app.dispatch('history/'+action,dict(session_id='s',utterance_id='u')),{'ok':True})
                self.assertEqual(len(seen),1)
