"""Selftests for hunt/exif.py and hunt/photosearch.py (both with stand-ins: no exiftool or network needed)."""
from hunt import exif, photosearch

exif.selftest()
photosearch.selftest()
