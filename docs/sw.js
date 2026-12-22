// Network first, so a new week shows as soon as it's published; the cache is
// only for when the kitchen Wi-Fi drops. build.py fills in the version.
const VERSION = "2026-12-22-b277ad54";
const PRECACHE = ["./", "apple-touch-icon.png", "art/apple-sharlotka.svg", "art/crispy-miso-tofu-with-garlic-bok-choy.svg", "art/cucumber-tomato-dill-salad.svg", "art/dill-mustard-salmon-with-roasted-roots.svg", "art/green-salad-with-mustard-vinaigrette.svg", "art/halloumi-and-winter-roots-traybake.svg", "art/halloumi-tacos-with-apple-cabbage-slaw.svg", "art/kefir-oat-pancakes.svg", "art/loaded-sweet-potato.svg", "art/mulled-wine.svg", "art/soba-edamame-bowl.svg", "art/tagine.svg", "art/white-bean-kale-and-lemon-soup.svg", "fonts/OFL-Archivo.txt", "fonts/OFL-Inter.txt", "fonts/archivo-latin-700-normal.woff2", "fonts/archivo-latin-900-normal.woff2", "fonts/inter-latin-400-normal.woff2", "fonts/inter-latin-600-normal.woff2", "icon-192.png", "icon-512.png", "index.html", "manifest.webmanifest", "quick.html", "r/apple-sharlotka.html", "r/crispy-miso-tofu-with-garlic-bok-choy.html", "r/cucumber-tomato-dill-salad.html", "r/dill-mustard-salmon-with-roasted-roots.html", "r/green-salad-with-mustard-vinaigrette.html", "r/halloumi-and-winter-roots-traybake.html", "r/halloumi-tacos-with-apple-cabbage-slaw.html", "r/kefir-oat-pancakes.html", "r/loaded-sweet-potato.html", "r/mulled-wine.html", "r/soba-edamame-bowl.html", "r/tagine.html", "r/white-bean-kale-and-lemon-soup.html", "site.css", "site.js", "week.html"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET" || new URL(req.url).origin !== location.origin) return;
  e.respondWith(
    fetch(req.url, { cache: "no-cache", credentials: "same-origin" })
      .then(res => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(VERSION).then(c => c.put(req, copy));
        }
        return res;
      })
      .catch(() =>
        caches.match(req, { ignoreSearch: true })
          .then(hit => hit || (req.mode === "navigate" ? caches.match("index.html") : Response.error()))
      )
  );
});
