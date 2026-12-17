"""Removing unused ComfyUI models: only files still unused on a second look are recycled."""

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import comfy
import comfyclean
import modelmap
from i18n import t


class RecycleUnusedTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='comfyclean_')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.models = self.root / 'models' / 'loras'
        self.flows = self.root / 'user'
        self.models.mkdir(parents=True)
        self.flows.mkdir()
        self.old = self.model('old.safetensors')
        self.other = self.model('other.safetensors')
        self.workflow('base.json', 'something-else.safetensors')
        self.recycled = []
        patcher = patch.object(comfyclean.windows, 'recycle', side_effect=self.fake_recycle)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_recycle(self, path, hwnd):
        self.recycled.append(Path(path).name)
        os.remove(path)

    def model(self, name):
        path = self.models / name
        path.write_bytes(b'weights')
        return {'path': str(path), 'size': 7}

    def workflow(self, name, model):
        graph = {'nodes': [{'widgets_values': [model]}]}
        (self.flows / name).write_text(json.dumps(graph), encoding='utf-8')

    def run_cleanup(self, rows, accepted_issues=0, workflow_roots=None):
        return comfyclean.recycle_unused(
            rows, [str(self.root / 'models')], workflow_roots or [str(self.flows)], 0, threading.Event(),
            accepted_issues, Mock(), Mock())

    def test_recycles_only_the_rows_asked_for(self):
        removed, errors = self.run_cleanup([self.old])
        self.assertEqual((removed, errors, self.recycled), ([self.old], [], ['old.safetensors']))
        self.assertTrue(Path(self.other['path']).exists())

    def test_keeps_a_model_a_new_workflow_now_uses(self):
        self.workflow('new.json', 'old.safetensors')
        removed, errors = self.run_cleanup([self.old, self.other])
        self.assertEqual(removed, [self.other])
        self.assertEqual(len(errors), 1)
        self.assertTrue(Path(self.old['path']).exists())

    def test_keeps_a_file_that_changed_size(self):
        Path(self.old['path']).write_bytes(b'downloaded again')
        removed, errors = self.run_cleanup([self.old])
        self.assertEqual((removed, len(errors), self.recycled), ([], 1, []))

    def test_keeps_a_hard_linked_file(self):
        os.link(self.old['path'], self.root / 'shared.bin')
        removed, errors = self.run_cleanup([self.old])
        self.assertEqual((removed, len(errors), self.recycled), ([], 1, []))

    def test_removes_nothing_when_a_workflow_folder_is_gone(self):
        with self.assertRaises(OSError):
            self.run_cleanup([self.old], workflow_roots=[str(self.flows), str(self.root / 'unplugged')])
        self.assertEqual(self.recycled, [])

    def test_refuses_symlinked_workflow_root_even_with_accepted_issues(self):
        real_target = self.root / 'real-flows'
        real_target.mkdir()
        link = self.root / 'link-flows'
        try:
            link.symlink_to(real_target, target_is_directory=True)
        except OSError:
            self.skipTest('symlink creation requires privilege')
        with self.assertRaises(OSError):
            self.run_cleanup([self.old], accepted_issues=2, workflow_roots=[str(self.flows), str(link)])
        self.assertEqual(self.recycled, [])

    def test_removes_nothing_when_a_new_workflow_cannot_be_read(self):
        (self.flows / 'broken.json').write_text('{not json', encoding='utf-8')
        with self.assertRaises(OSError) as error:
            self.run_cleanup([self.old])
        self.assertIn(t('comfy.issue.workflow'), str(error.exception))
        self.assertEqual(self.recycled, [])

    def test_names_the_use_of_an_insightface_model(self):
        row = {'name': 'glintr100.onnx', 'path': r'C:\ComfyUI\models\insightface\models\antelopev2\glintr100.onnx',
               'status': comfy.STATUS_UNUSED}
        self.assertIn(modelmap.kind_label('face'), comfy.category_label(row))
        self.assertIn('InsightFace', comfy.category_label(row))
        self.assertIn(t('comfy.onnx.recognition'), comfy.category_label(row))

    def test_missing_model_uses_reference_path_instead_of_workflow_location(self):
        row = {'name': 'loras/unknown.safetensors', 'path': r'C:\ComfyUI\user\video.json',
               'status': comfy.STATUS_MISSING}
        self.assertEqual(comfy.category_label(row), modelmap.kind_label('lora'))

    def test_skipped_model_category_folder_is_classified(self):
        issue = comfy.AuditIssue(r'C:\StableMatrix\Data\Models\ESRGAN', 'offline', False)
        self.assertIn(modelmap.kind_label('upscale'), issue.description())

    def test_without_workflow_evidence_nothing_is_unused(self):
        (self.flows / 'base.json').unlink()
        removed, errors = self.run_cleanup([self.old])
        self.assertEqual((removed, len(errors), self.recycled), ([], 1, []))

    def test_workflow_models_extracts_nested_subgraphs_properties_and_pt2(self):
        doc = {
            'nodes': [
                {'properties': {'models': [{'name': 'wan2.2_t2v_14b_fp8.safetensors'}]}},
            ],
            'definitions': {
                'subgraphs': [
                    {'nodes': [{'widgets_values': ['whisper_audio_encoder.pt2']}]},
                ],
            },
        }
        recognized, keys = comfy.workflow_models(doc)
        self.assertTrue(recognized)
        self.assertEqual(keys, {'wan2.2_t2v_14b_fp8.safetensors', 'whisper_audio_encoder.pt2'})

    def test_looks_like_models_recognizes_modern_comfy_folders(self):
        models_dir = self.root / 'standalone_models'
        (models_dir / 'audio_encoders').mkdir(parents=True)
        (models_dir / 'model_patches').mkdir(parents=True)
        self.assertTrue(comfy.looks_like_models(models_dir))


if __name__ == '__main__':
    unittest.main()
