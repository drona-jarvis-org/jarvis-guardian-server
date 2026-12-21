# The management portal: static files on nginx.
#
# No build step and no node_modules. The portal is plain HTML, CSS and
# JavaScript, so this image has no npm dependency tree to audit, nothing to
# pin, and nothing that can be swapped under it between a review and a
# deploy. For a tool whose job is protecting sensitive data, a UI with zero
# third-party JavaScript is worth more than a framework.
FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY index.html style.css app.js /usr/share/nginx/html/
COPY entrypoint.sh /docker-entrypoint.d/40-portal-config.sh
RUN chmod +x /docker-entrypoint.d/40-portal-config.sh

EXPOSE 80
