#!/usr/bin/env bash
# Offline stand-in for xclip: captures what would be copied to the clipboard.
cat >>"${STUB_CLIP_FILE:?}"
