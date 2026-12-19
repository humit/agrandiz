"""Offline PyiCloudService test double driven by FAKE_MODE. Synthetic data only.

Modes: ok | toomany | fail | auth | mfa | sleep | sensitive | direct | download | badroot
"""
import os
import sys
import time
from datetime import datetime, timezone
from types import SimpleNamespace

from pyicloud_ipd.exceptions import PyiCloudFailedLoginException
from pyicloud_ipd.item_type import AssetItemType
from pyicloud_ipd.version_size import AssetVersionSize

SENSITIVE = "SENSITIVE-MARKER-PATH-B"


def _asset(i):
    movie = i % 5 == 4
    a_fields = {
        "assetDate": {"value": 1700000000000 + i * 1000},
        "timeZoneOffset": {"value": 0} if i % 2 == 0 else {"value": None},  # 0 is valid, None is null
        "isFavorite": {"value": False},  # False is a valid value
        "captionEnc": {"value": None},
        "keywordsEnc": {"value": ""},
    }
    if movie:
        if i % 3 == 0:
            a_fields["duration"] = {"value": 0}
        elif i % 3 == 1:
            a_fields["duration"] = {"value": None}
        # i % 3 == 2: key missing
    m_fields = {
        "itemType": {"value": "com.apple.quicktime-movie" if movie else "public.jpeg"},
        "resOriginalFingerprint": {"value": "synthetic-fp-%02d" % i},
        "filenameEnc": {"value": "c3ludGhldGlj"},
    }
    versions = {AssetVersionSize.ORIGINAL: SimpleNamespace(checksum="synthetic-checksum-%02d" % i)}
    return SimpleNamespace(
        _asset_record={"recordName": "synthetic-asset-%02d" % i, "fields": a_fields},
        _master_record={"recordName": "synthetic-master-%02d" % i, "fields": m_fields},
        item_type=AssetItemType.MOVIE if movie else AssetItemType.IMAGE,
        has_asset_date=True,
        asset_date=datetime.fromtimestamp(1700000000 - i * 60, tz=timezone.utc),
        is_screenshot=False,
        versions=versions,
        synthetic_name_id7="SYNTH_%04d_abcdef%d" % (i, i % 10),
    )


class _Library:
    def __init__(self, count):
        self.count = count

    def ensure_indexing_checked(self):
        pass

    @property
    def all(self):
        return (_asset(i) for i in range(self.count))


class PyiCloudService:
    def __init__(self, domain, apple_id, password_provider, cookie_directory=None, **_kw):
        mode = os.environ.get("FAKE_MODE", "ok")
        self.mode = mode
        self.requires_2fa = mode == "mfa"
        self.requires_2sa = False
        if mode == "sensitive":
            print(SENSITIVE + " " + apple_id)
            print(SENSITIVE + " stderr", file=sys.stderr)
        if mode == "auth":
            assert password_provider() is None
            raise PyiCloudFailedLoginException("synthetic: session not accepted")
        if mode == "fail":
            raise RuntimeError("synthetic failure " + SENSITIVE)
        if mode == "sleep":
            time.sleep(60)
        if mode == "direct":
            import requests
            requests.get("https://setup.icloud.com.evil.invalid/setup/ws/1/validate", timeout=1)
        if mode == "download":
            import pyicloud_ipd.services.photos as photos_mod
            photos_mod.download_asset(None, "https://synthetic.invalid/media")

    def request_pcs_consent(self, app_name="photos"):
        pass

    def _get_webservice_url(self, key):
        if self.mode == "badroot":
            return "https://ckdatabasews.icloud.com.evil.invalid"
        return "https://p00-ckdatabasews.icloud.com:443"

    @property
    def photos(self):
        return _Library(30 if self.mode == "toomany" else 12)
