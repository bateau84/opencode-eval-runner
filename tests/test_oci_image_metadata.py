"""Provider-free regression for registry-published runtime image metadata."""
import json
import subprocess
import unittest
from unittest.mock import patch

from runner.oci_image import (
    IMAGE_ADAPTER_LABEL, IMAGE_VERSION_LABEL, LEGACY_IMAGE_VERSION_LABEL,
    SUPPORTED_INVOKE_ADAPTER_ID, SUPPORTED_OPENCODE_VERSION,
    ImageSelectionError, verify_local_opencode_image,
)

IMAGE_ID = 'sha256:' + 'a' * 64
REPO_DIGEST = 'ghcr.io/bateau84/opencode-eval-runner:opencode-edge@sha256:' + 'b' * 64


class ImageMetadataTests(unittest.TestCase):
    def verify(self, labels, identity=IMAGE_ID, **record_overrides):
        record = {'Id': IMAGE_ID, 'RepoDigests': [REPO_DIGEST], 'Config': {'Labels': labels}} | record_overrides
        result = subprocess.CompletedProcess([], 0, json.dumps(record), '')
        with patch('runner.oci_image.subprocess.run', return_value=result) as inspect:
            prefix, _ = verify_local_opencode_image('podman', identity, {})
            self.assertEqual(prefix, ['podman', '--remote=false'])
            inspect.assert_called_once()
            self.assertEqual(inspect.call_args.args[0][-1], identity)

    def labels(self, **overrides):
        return {IMAGE_ADAPTER_LABEL: SUPPORTED_INVOKE_ADAPTER_ID,
                IMAGE_VERSION_LABEL: SUPPORTED_OPENCODE_VERSION,
                LEGACY_IMAGE_VERSION_LABEL: 'opencode-edge'} | overrides

    def test_published_release_tag_and_runtime_version_are_independent(self):
        self.verify(self.labels())
        self.verify(self.labels(), REPO_DIGEST)
        self.verify(self.labels(**{LEGACY_IMAGE_VERSION_LABEL: 'opencode-v1.2.3'}))

    def test_legacy_local_image_still_requires_exact_runtime_version(self):
        self.verify({IMAGE_ADAPTER_LABEL: SUPPORTED_INVOKE_ADAPTER_ID,
                     LEGACY_IMAGE_VERSION_LABEL: SUPPORTED_OPENCODE_VERSION})
        with self.assertRaises(ImageSelectionError):
            self.verify({IMAGE_ADAPTER_LABEL: SUPPORTED_INVOKE_ADAPTER_ID,
                         LEGACY_IMAGE_VERSION_LABEL: 'opencode-edge'})

    def test_mismatched_explicit_runtime_label_cannot_fall_back(self):
        for runtime in ('2.2.1', '', None):
            with self.subTest(runtime=runtime), self.assertRaises(ImageSelectionError):
                self.verify(self.labels(**{IMAGE_VERSION_LABEL: runtime,
                                           LEGACY_IMAGE_VERSION_LABEL: SUPPORTED_OPENCODE_VERSION}))

    def test_adapter_and_immutable_identity_still_required(self):
        with self.assertRaises(ImageSelectionError):
            self.verify(self.labels(**{IMAGE_ADAPTER_LABEL: 'wrong'}))
        with self.assertRaises(ImageSelectionError):
            self.verify(self.labels(), Id='sha256:' + 'c' * 64)
        with self.assertRaises(ImageSelectionError):
            self.verify(self.labels(), REPO_DIGEST, RepoDigests=[])


if __name__ == '__main__':
    unittest.main()
