# The front of the public demo: the app's own frontend built with the demo flag,
# and an nginx that runs without root. Built from the repository root:
#
#     docker build -f app/demo/web.Dockerfile -t blpl-demo-web .
FROM node:20-alpine AS build
WORKDIR /app
COPY app/frontend/package.json app/frontend/package-lock.json ./
RUN npm ci
COPY app/frontend/ ./
COPY app/demo/csp.mjs /build/
# Read by Vite at build time, so it is this image that is the demo.
ENV VITE_BLPL_DEMO=1
RUN npm run build && node /build/csp.mjs dist/index.html > /build/csp.conf
# The demo has no administrators and no KiCad desktop.
RUN rm -r dist/admin.html dist/kicad-desktop-notice.js

FROM nginx:1.31-alpine
COPY app/demo/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /build/csp.conf /etc/nginx/csp.conf
COPY --from=build /app/dist /usr/share/nginx/html
USER nginx
EXPOSE 8080
# Not the image's own entrypoint: it edits files under /etc/nginx at start, and
# the root filesystem is read-only here.
ENTRYPOINT ["nginx", "-g", "daemon off;"]
