"""Isolate tests of the original footer from the current user's animal profile."""

import os
import tempfile
import unittest
from unittest.mock import patch


def use_empty_home():
    directory = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(directory.cleanup)
    replaced = patch.dict(os.environ, HOME=directory.name, USERPROFILE=directory.name)
    replaced.start()
    unittest.addModuleCleanup(replaced.stop)
