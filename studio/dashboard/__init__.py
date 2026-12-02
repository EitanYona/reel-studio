"""Read-only status dashboard: `studio dashboard` serves a web page of every video's status.

status.py  works out each video's bucket from the tables (nothing is stored)
postiz.py  asks Postiz whether each scheduled post really went out (cached, read-only)
server.py  the HTTP server: the page, /api/status, /api/videos/<id>, /media/<id>/<file>
"""
