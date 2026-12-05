/* mini-ads publisher tag.
 *
 * Put <div data-miniads-slot="top" data-page="sports" data-kw="running shoes"></div>
 * on a page, then load this script. For each slot it asks /serve for an ad,
 * draws it, and sends a view beacon once at least 50% of the ad has been on
 * screen for 1 continuous second (the MRC display viewability rule).
 */
(function () {
  var script = document.currentScript;
  var base = script ? new URL(script.src).origin : "";

  function uid() {
    var key = "miniads_uid";
    var id = null;
    try { id = localStorage.getItem(key); } catch (e) {}
    if (!id) {
      id = Math.random().toString(36).slice(2) + Date.now().toString(36);
      try { localStorage.setItem(key, id); } catch (e) {}
    }
    return id;
  }

  function esc(s) {
    var d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML;
  }

  function render(el, ad) {
    var box = document.createElement("div");
    box.className = "miniads-ad";
    box.style.cssText = "border:1px solid #ccc;border-radius:6px;padding:10px;margin:6px 0;font-family:sans-serif;";
    box.innerHTML =
      '<span style="font-size:11px;color:#777">Ad</span> ' +
      '<a href="' + base + ad.click_url + '" rel="sponsored noopener" target="_blank" ' +
      'style="font-size:17px;color:#1a0dab;text-decoration:none">' + esc(ad.headline) + "</a>" +
      '<div style="color:#006621;font-size:13px">' + esc(ad.display_url) + "</div>" +
      '<div style="color:#444;font-size:14px">' + esc(ad.description) + "</div>";
    el.appendChild(box);
    watchViewable(box, base + ad.view_url);
  }

  function beacon(url) {
    if (navigator.sendBeacon) { navigator.sendBeacon(url); }
    else { fetch(url, { method: "POST", keepalive: true }); }
  }

  function watchViewable(node, url) {
    if (!("IntersectionObserver" in window)) return;
    var timer = null;
    var sent = false;
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (sent) return;
        if (e.intersectionRatio >= 0.5) {
          if (!timer) {
            timer = setTimeout(function () {
              sent = true;
              beacon(url);
              io.disconnect();
            }, 1000);
          }
        } else if (timer) {
          clearTimeout(timer);
          timer = null;
        }
      });
    }, { threshold: [0, 0.5, 1] });
    io.observe(node);
  }

  function fill(el) {
    var params = new URLSearchParams({
      slot: el.getAttribute("data-miniads-slot") || "",
      page: el.getAttribute("data-page") || "",
      kw: el.getAttribute("data-kw") || "",
      n: el.getAttribute("data-n") || "1",
      uid: uid()
    });
    fetch(base + "/serve?" + params.toString())
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data.ads || !data.ads.length) { el.style.display = "none"; return; }
        data.ads.forEach(function (ad) { render(el, ad); });
      })
      .catch(function () { el.style.display = "none"; });
  }

  document.querySelectorAll("[data-miniads-slot]").forEach(fill);
})();
