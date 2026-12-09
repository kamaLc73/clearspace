"""Clearspace: disk analyzer and safe cleaner for Windows.

  core/      safety rules and the action log, Windows API helpers, background jobs
  analyze/   disk usage: scanner, NTFS file table reader, scan history
  clean/     junk, programs, leftovers, duplicates and the other cleaners
  maintain/  software and driver updates, Windows repair, browser extensions
  speedup/   startup programs, performance monitor
  setup/     install and uninstall, scheduled cleaning
  server.py  the local web server behind the interface, and the command line
  web/       the interface (HTML, CSS, JavaScript)
"""
__version__ = "1.3.3"
