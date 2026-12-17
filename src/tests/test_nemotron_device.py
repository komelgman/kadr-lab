"""V5-NEMOTRON-CUDA-1215. ADR-004. Never start a CPU stream after a GPU preflight."""
import sys
import unittest
from unittest.mock import Mock, patch

from engine.media.recognition.diarization import Nemotron, VoiceProbe, profile


class NemotronDeviceTests(unittest.TestCase):
    def setUp(self):
        self.model = Nemotron('.')
        self.model.stream = Mock()
        self.model.stream.feed.return_value = []
        self.model.model = Mock()
        self.torch = Mock()
        self.torch.cuda.is_available.return_value = True
        self.torch.cuda.is_bf16_supported.return_value = True
        self.torch.cuda.mem_get_info.return_value = (1024**3, 24*1024**3)
        modules = patch.dict(sys.modules, torch=self.torch)
        modules.start()
        self.addCleanup(modules.stop)

    def test_prepare_places_once_on_cuda_even_with_less_than_two_gib_free(self):
        with patch.object(VoiceProbe, 'load', return_value=None):
            self.model.handle('prepare', None, None)
            self.model.handle('prepare', None, None)
        self.model.model.to.assert_called_once_with(device='cuda', dtype=self.torch.bfloat16)
        self.assertEqual(self.model.device, 'cuda')
        self.assertNotIn('diarization_min_free_mib', profile())
        device, _ = self.model.handle('analyze', ([], 'session', 0.), Mock())
        self.assertEqual(device, 'cuda')

    def test_unavailable_cuda_never_runs_on_cpu(self):
        self.torch.cuda.is_available.return_value = False
        with self.assertRaisesRegex(ValueError, 'CUDA'):
            self.model.handle('prepare', None, None)
        self.model.stream.feed.assert_not_called()

    def test_allocation_failure_does_not_select_cpu(self):
        self.model.model.to.side_effect = RuntimeError('allocation failed')
        with patch.object(VoiceProbe, 'load', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'allocation failed'):
                self.model.handle('prepare', None, None)
        self.assertIsNone(self.model.device)
        self.model.stream.feed.assert_not_called()
