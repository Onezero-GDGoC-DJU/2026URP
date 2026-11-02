FROM caddy:2-alpine
COPY Caddyfile /etc/caddy/Caddyfile
# ORIGIN_VERIFY가 비어 있으면 헤더 검사가 무력화되므로 기동하지 않는다.
CMD ["sh", "-c", "[ -n \"$ORIGIN_VERIFY\" ] || { echo 'ORIGIN_VERIFY not set' >&2; exit 1; }; exec caddy run --config /etc/caddy/Caddyfile --adapter caddyfile"]
