"""A routine script with an inline metadata header, for the script and then_script tests."""

from __future__ import annotations

SCRIPT = '''# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""probe — env and args probe for the scripts tests.

net: none
fs: roots
secrets: PROC_TOKEN, OPT_TOKEN?
"""
import json
import os
import sys

print(json.dumps({"args": sys.argv[1:],
                  "token": os.environ.get("PROC_TOKEN"),
                  "opt": os.environ.get("OPT_TOKEN"),
                  "other": os.environ.get("OTHER_KEY"),
                  "gu_home": os.environ.get("GLOBAL_UTILS_HOME")}))
'''
