# Lessons — refactor-parallel-project

## 2026-12-12 — Two-repo seams and the hosted environment plan

- One env-var setting per repository role keeps the split tractable: `MMM_SCAFFOLDING_REPO` (roadmap/, done/, ci_fixes/ inputs) and `MMM_WORKING_REPO` (dashboard reads/saves) both default to the script's own repo root, so unset behavior stays byte-identical and the move is a configuration change rather than a rewrite. The README stays a game-repo artefact: only its roadmap inputs follow the setting.
- `scripts/ci.py --dry-run` still runs the test suite and the README refresh; only git operations and `done/` writes are gated — previewing on a dirty tree has real effects.
- The band site is not a separate deployment: `mysite/urls.py` serves `MMM/band_views.py` at the root of the same Django project, so "deploy the band site" means running `scripts/production.py` — and the deployment-source selector must carry the band site with `magical masters`.
- The dashboard follows its host by co-location, not by remote reads: `scripts/production.py` sets `MMM_WORKING_REPO` to its own repo root, and `MMM/dashboard_data.py` plus `MMM/opencode_server.py` read host-local files, `git`, `gh`, `~/.local/share/opencode/opencode.db`, and `~/.local/state/opencode/service.json`. Running the deploy from a checkout on another host moves every dashboard read and action there with ~no code change; an SSH-backed layer would wrap nearly every function and be discarded once agents run on that host.
- Those reads already degrade safely: `_session_db` returns None when the DB is missing and `server_report`/the send-prompt view catch `OSError`, so a host without OpenCode shows empty meters instead of a 500.
- `STEERING.md` is live-only and machine-local by design (gitignored): it steers the agents running on that machine, so steering saves never commit, push, or sync between hosts.
- A cloudflared tunnel ID must never be reused on a second host — Cloudflare would load-balance live traffic across both. A host migration needs its own tunnel credentials and a DNS repoint as the cutover switch.
