#!/usr/bin/env python3
"""Версия релиза: на теге — из имени тега (v1.2.3 -> 1.2.3),
на workflow_dispatch — из VERSION в корне репо."""
import os

tag = os.environ.get("GITHUB_REF_NAME", "")
if tag.startswith("v") and tag[1:]:
    print(tag[1:])
else:
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "..", "VERSION"), encoding="utf-8") as f:
        print(f.read().strip())
