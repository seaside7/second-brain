# AI Content Studio website

Static pages: `index.html` (homepage), `privacy.html`, `terms.html`, `404.html`, `styles.css`.
No build step, no scripts, no external resources. Keep it that way: the security headers in
`nginx/contentstudio.conf` forbid scripts and third-party content.

## Deploy (on the VPS)

    cd /home/ubuntu/projects/second-brain && git pull --ff-only origin main
    S=sites/contentstudio
    sudo cp $S/index.html $S/privacy.html $S/terms.html $S/404.html $S/styles.css /var/www/contentstudio/
    sudo nginx -t && sudo systemctl reload nginx

The nginx config lives at `/etc/nginx/sites-available/contentstudio` (copy of `nginx/contentstudio.conf`).
Certificate: `/etc/letsencrypt/live/contentstudio.itsmesaid.id/`, renewed by the certbot timer.

## Before Google OAuth review

- Replace the `[contact email to be added before Google review]` placeholders in `privacy.html` and `terms.html`.
- Keep the policy in line with the code: `.agent/skills/content-studio/scripts/youtube.py` defines the scopes and API calls.
