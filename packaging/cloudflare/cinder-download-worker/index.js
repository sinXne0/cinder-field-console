const CHUNK_PREFIX = "chunks/";

function headers(name, size) {
  return {
    "content-type": "application/zstd",
    "content-length": String(size),
    "content-disposition": `attachment; filename="${name}"`,
    "cache-control": "public, max-age=31536000, immutable",
    "accept-ranges": "none",
  };
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "PUT" && url.pathname === "/upload") {
      if (request.headers.get("x-upload-key") !== env.UPLOAD_KEY) {
        return new Response("forbidden\n", { status: 403 });
      }
      const key = url.searchParams.get("key") || "";
      if (!key.startsWith(CHUNK_PREFIX) || key.length > 120) {
        return new Response("bad key\n", { status: 400 });
      }
      await env.BUCKET.put(key, request.body);
      return new Response("ok\n");
    }

    if (request.method !== "GET" && request.method !== "HEAD") {
      return new Response("method not allowed\n", { status: 405 });
    }

    const name = url.pathname.replace(/^\/+/, "") || "cinder";
    if (name.endsWith(".sha256")) {
      const obj = await env.BUCKET.get("cinder/" + name);
      if (!obj) return new Response("not found\n", { status: 404 });
      return new Response(obj.body, {
        headers: {
          "content-type": "text/plain; charset=utf-8",
          "cache-control": "public, max-age=31536000, immutable",
        },
      });
    }

    const match = name.match(/^cinder-cardputerzero-(.+)\.img\.zst$/);
    const version = match ? match[1] : "";
    let listed = version
      ? await env.BUCKET.list({ prefix: `${CHUNK_PREFIX}${version}/` })
      : { objects: [] };
    if (!listed.objects.length) {
      listed = await env.BUCKET.list({ prefix: CHUNK_PREFIX });
    }
    const chunks = listed.objects.sort((a, b) => a.key.localeCompare(b.key));
    if (!chunks.length) {
      return new Response("not found\n", { status: 404 });
    }
    const total = chunks.reduce((sum, item) => sum + item.size, 0);
    if (request.method === "HEAD") {
      return new Response(null, { headers: headers(name, total) });
    }

    let index = 0;
    let reader = null;
    const stream = new ReadableStream({
      async pull(controller) {
        while (true) {
          if (!reader) {
            if (index >= chunks.length) {
              controller.close();
              return;
            }
            const object = await env.BUCKET.get(chunks[index++].key);
            if (!object) continue;
            reader = object.body.getReader();
          }
          const { done, value } = await reader.read();
          if (done) {
            reader = null;
            continue;
          }
          controller.enqueue(value);
          return;
        }
      },
    });
    return new Response(stream, { headers: headers(name, total) });
  },
};
