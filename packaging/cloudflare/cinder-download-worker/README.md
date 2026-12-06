# Cinder download Worker

Streams the Cinder `.img.zst` from chunked R2 objects and serves the
`.sha256`. The public URL is:

```text
https://download.darkseclabs.com/cinder-cardputerzero-<version>.img.zst
```

## Setup

```sh
cd packaging/cloudflare/cinder-download-worker
npx wrangler deploy
printf '%s' "$CINDER_UPLOAD_KEY" | npx wrangler secret put UPLOAD_KEY
```

`wrangler.toml` binds the `cinder-downloads` R2 bucket and attaches the
`download.darkseclabs.com` custom domain.

## Upload

`tools/publish-image.sh` splits the `.zst` into 80 MiB parts and uploads them
to `chunks/<version>/part-*` with `PUT /upload?key=...` and the
`x-upload-key` header. The Worker streams those parts in order for the public
download URL.

Small files such as the SHA-256 and the blinkie stay on the `dl.darkseclabs.com`
R2 custom domain.
