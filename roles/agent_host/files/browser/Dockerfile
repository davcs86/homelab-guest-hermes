# Playwright's image of the release Patchright 1.66.1 is made from: both want the same Chromium, which is already in it.
FROM mcr.microsoft.com/playwright:v1.66.1-noble@sha256:6e51ecafc37cbc4a35e851b5610767561f89e7f0de7d2e91032b74a24f854199
WORKDIR /opt/web-pages
COPY package.json package-lock.json ./
# The only step with a network. It runs no code of a package.
RUN npm ci --ignore-scripts --omit=dev --no-audit --no-fund
USER pwuser
WORKDIR /tmp
# The container has no restart policy (Docker would start it before the network rule is loaded): a server that ends is started again here.
ENTRYPOINT ["/bin/sh", "-c", "while :; do node /opt/web-pages/node_modules/patchright/cli.js mcp \"$@\"; sleep 2; done", "web-pages"]
