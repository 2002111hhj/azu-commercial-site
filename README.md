# AZU Commercial Site

Source for https://azu.qd.je/ — single-file site (`index.html`), signed AZU.

## Auto-deploy
The Tokyo VPS pulls `index.html` from this repo every 5 minutes via
`deploy-pull.sh` (cron, root). The script verifies the page (AZU signature,
8 product cards, no school names), backs up the previous version
(`index.html.bak-<timestamp>`, last 10 kept), then installs atomically.
No SSH keys or secrets are stored in GitHub; the site content is public.

Push a new `index.html` to `main` and it goes live within ~5 minutes.
Rollback: on the VPS, copy the newest `index.html.bak-*` over `index.html`,
or revert the commit here and wait for the next pull.
