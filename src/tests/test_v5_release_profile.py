"""One profile for new sessions, including launches without a UI selection."""
import unittest
from unittest.mock import Mock

from engine.contracts import PROFILES, ProfileResolution, SessionCommand, validate_command
from engine.shared.errors import APIError
from lab.adapters.engine import EngineClient

V5 = dict(id="ru-single-voice-react", version="5")
RETIRED = [dict(id=name, version="1") for name in
           ("ru-single-voice", "ru-single-voice-sgr", "ru-single-voice-participants")]
RETIRED += [dict(V5, version=str(v)) for v in range(1, 5)]


class ReleaseProfileTests(unittest.TestCase):
    def test_only_v5_advertised(self):
        self.assertEqual(PROFILES, [V5])

    def test_retired_policies_cannot_be_selected_in_process(self):
        from engine.audio_translation.workflows import configuration, graph
        from engine.contracts import react_options

        for profile in RETIRED:
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                configuration(profile)
        for retired in ("window", "language", "reasoning", "direct"):
            with self.subTest(graph=retired), self.assertRaises((KeyError, ValueError)):
                graph(retired)
        with self.assertRaises(ValueError):
            react_options(dict(V5,version="4"))

    def test_resolution_and_new_sessions_agree(self):
        for command, args in [
            (ProfileResolution, dict(video_signature=[1, 2, 3, 4])),
            (SessionCommand, dict(client="lab", mode="playback", source=dict(kind="file", path="film.mp4"))),
        ]:
            self.assertEqual(validate_command(command, dict(args,profile=V5)).profile.model_dump(), V5)
            for profile in RETIRED:
                with self.subTest(command=command.__name__,profile=profile):
                    with self.assertRaises(APIError) as caught:
                        validate_command(command,dict(args,profile=profile))
                    self.assertEqual((caught.exception.status,caught.exception.code),(422,"profile_incompatible"))

    def test_scene_and_watch_default_to_v5(self):
        client = EngineClient(".", ".")
        client.ensure = Mock()
        client.request = Mock(return_value=dict(session_id="session"))
        client.public = lambda state: state
        client.start("clip.mp4", 0., 10., "clip")
        client.watch("clip.mp4", {}, "clip")
        self.assertEqual([c.args[2]["profile"] for c in client.request.call_args_list], [V5,V5])
