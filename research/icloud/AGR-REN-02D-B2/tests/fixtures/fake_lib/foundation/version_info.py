"""Synthetic version_info; FAKE_VERSION / FAKE_COMMIT let tests simulate a wrong pin."""
import os

version = os.environ.get("FAKE_VERSION", "1.36.2")
commit_sha = os.environ.get("FAKE_COMMIT", "7c6eb78")
