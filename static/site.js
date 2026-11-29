// Kitchen: today's day, ingredient/step ticks, timers, keep-screen-on.
// Everything is optional: each part only runs if its markup is on the page.
(() => {
  const root = document.documentElement.dataset.root || "";
  const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const store = {
    get(area, key, fallback) { try { return JSON.parse(window[area].getItem(key)) ?? fallback } catch (e) { return fallback } },
    set(area, key, value) { try { window[area].setItem(key, JSON.stringify(value)) } catch (e) {} },
  };

  // Today: show today's day, or the one in the URL hash, with prev/next.
  const holder = document.querySelector("[data-today]");
  if (holder) {
    const days = [...holder.querySelectorAll(".day")];
    const dates = days.map(d => d.dataset.date);
    const rel = document.getElementById("rel"), label = document.getElementById("dlabel");
    const notice = document.getElementById("notice"), prev = document.getElementById("prev"), next = document.getElementById("next");
    const name = (k, arrow) => days[k] ? (arrow < 0 ? `‹ ${days[k].dataset.short}` : `${days[k].dataset.short} ›`) : "";
    let shown = -1;
    const show = (k, keepHash) => {
      shown = k;
      const today = ymd(new Date());
      days.forEach((d, j) => { d.hidden = j !== k });
      const diff = Math.round((new Date(dates[k] + "T12:00") - new Date(today + "T12:00")) / 864e5);
      rel.textContent = diff === 0 ? "Today" : diff === 1 ? "Tomorrow" : diff === -1 ? "Yesterday" : diff > 0 ? `In ${diff} days` : `${-diff} days ago`;
      label.textContent = days[k].dataset.label;
      prev.textContent = name(k - 1, -1) || "‹"; prev.disabled = k === 0;
      next.textContent = name(k + 1, 1) || "›"; next.disabled = k === days.length - 1;
      if (!keepHash) history.replaceState(null, "", dates[k] === today ? location.pathname : "#" + dates[k]);
    };
    const pickToday = () => {
      const today = ymd(new Date());
      const k = dates.indexOf(today);
      notice.hidden = k >= 0;
      if (today < dates[0]) notice.textContent = `This plan starts ${days[0].dataset.label}.`;
      else if (k < 0) notice.textContent = `This plan ended ${days[days.length - 1].dataset.label}. The new week appears after Sunday's update.`;
      return k >= 0 ? k : today < dates[0] ? 0 : days.length - 1;
    };
    document.querySelector(".dayswitch").hidden = false;
    const fromHash = dates.indexOf(location.hash.slice(1));
    const start = pickToday();
    show(fromHash >= 0 ? fromHash : start, fromHash >= 0);
    prev.addEventListener("click", () => shown > 0 && show(shown - 1));
    next.addEventListener("click", () => shown < days.length - 1 && show(shown + 1));
    // Left open overnight: move on to the new day when the page comes back.
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible" && !location.hash) show(pickToday());
    });
  }

  // Week: mark today's card.
  const week = document.querySelector("[data-week]");
  if (week) {
    const today = ymd(new Date());
    week.querySelectorAll(".wday").forEach(c => c.classList.toggle("now", c.dataset.date === today));
  }

  // Recipe: ticks saved on this device, per week and recipe.
  const list = document.querySelector("[data-store]");
  if (list) {
    const key = list.dataset.store;
    const ticks = store.get("localStorage", key, {});
    list.querySelectorAll("input[type=checkbox]").forEach(c => { c.checked = !!ticks[c.id] });
    list.addEventListener("change", e => {
      if (e.target.type !== "checkbox") return;
      if (e.target.checked) ticks[e.target.id] = true; else delete ticks[e.target.id];
      store.set("localStorage", key, ticks);
    });
    document.getElementById("reset")?.addEventListener("click", () => {
      list.querySelectorAll("input[type=checkbox]").forEach(c => { c.checked = false });
      for (const k in ticks) delete ticks[k];
      store.set("localStorage", key, ticks);
    });
  }

  // Timers: several at once, survive a reload of the page.
  const tray = document.getElementById("timers");
  if (tray) {
    const key = "kitchen:timers:" + location.pathname;
    let timers = store.get("sessionStorage", key, []);
    let audio = null, iv = null;
    const save = () => store.set("sessionStorage", key, timers.map(({ label, end, rang }) => ({ label, end, rang })));
    const fmt = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    const beep = () => {
      try {
        if (!audio) return;
        const o = audio.createOscillator(), g = audio.createGain();
        o.frequency.value = 880; g.gain.value = 0.25;
        o.connect(g).connect(audio.destination); o.start(); o.stop(audio.currentTime + 0.6);
      } catch (e) {}
    };
    const update = () => {
      for (const t of timers) {
        const left = Math.max(0, Math.round((t.end - Date.now()) / 1000));
        t.el.querySelector(".clk").textContent = left ? fmt(left) : "Done";
        if (!left) {
          t.el.classList.add("ring");
          t.el.querySelector("button").textContent = "OK";
          if (!t.rang) { t.rang = true; save(); beep(); setTimeout(beep, 900); setTimeout(beep, 1800); }
        }
      }
      tray.hidden = !timers.length;
      document.body.classList.toggle("has-timers", timers.length > 0);
      if (!timers.length && iv) { clearInterval(iv); iv = null }
      if (timers.length && !iv) iv = setInterval(update, 500);
    };
    const add = t => {
      const el = document.createElement("div");
      el.className = "tm";
      el.innerHTML = '<span class="clk"></span><span class="lbl"></span><button type="button">Stop</button>';
      el.querySelector(".lbl").textContent = t.label;
      el.querySelector("button").addEventListener("click", () => {
        timers = timers.filter(x => x !== t); el.remove(); save(); update();
      });
      t.el = el;
      tray.append(el);
    };
    timers.forEach(add);
    update();
    document.addEventListener("click", e => {
      const b = e.target.closest(".t");
      if (!b) return;
      try { audio = audio || new (window.AudioContext || window.webkitAudioContext)(); audio.resume?.() } catch (x) {}
      const t = { label: b.dataset.label, end: Date.now() + b.dataset.min * 60000, rang: false };
      timers.push(t); add(t); save(); update();
    });
  }

  // Keep the screen on while a recipe is open (HTTPS only).
  const wake = document.getElementById("wake");
  if (wake) {
    const text = wake.querySelector(".wl");
    let lock = null, want = true;
    const ui = () => {
      wake.classList.toggle("on", !!lock);
      wake.setAttribute("aria-pressed", String(!!lock));
      text.textContent = !("wakeLock" in navigator) ? "Screen may sleep (not supported here)"
        : lock ? "Screen stays on" : want ? "Screen may sleep · tap to retry" : "Screen may sleep";
    };
    const request = async () => {
      if (!want || !("wakeLock" in navigator) || document.visibilityState !== "visible") return ui();
      try {
        lock = await navigator.wakeLock.request("screen");
        lock.addEventListener("release", () => { lock = null; ui() });
      } catch (e) { lock = null }
      ui();
    };
    wake.addEventListener("click", () => {
      if (lock) { want = false; lock.release().catch(() => {}); lock = null; ui() }
      else { want = true; request() }
    });
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") request() });
    request();
  }

  if ("serviceWorker" in navigator && location.protocol === "https:") {
    navigator.serviceWorker.register(root + "sw.js").catch(() => {});
  }
})();
