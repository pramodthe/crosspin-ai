"""Accounts, sessions, workspace membership and signed file links.

What is in here:

    - `passwords.py`: hashing and checking passwords (scrypt, standard library).
    - `sessions.py`: session tokens. The browser gets a random token once; the
      database keeps only its SHA-256 hash, with a sliding 30-day expiry.
    - `accounts.py`: sign up, log in, guest accounts, and the shapes returned.
    - `ratelimit.py`: at most 10 sign-ups, log-ins or guest starts per IP
      address in 10 minutes, counted in the database.
    - `access.py`: the FastAPI dependencies every endpoint uses. A person can
      reach a workspace, project, sheet, issue, rule, notice, run, lesson or
      knowledge base only if they belong to the workspace that holds it;
      anything else answers 404, as if it did not exist.
    - `signing.py`: the server secret and the signed, expiring links to
      stored files that PDF.js fetches without the session header.

`AUTH_REQUIRED=0` turns the checks off (the test suite does): no session is
needed, ids are the only key again, and file links are not signed.
"""
