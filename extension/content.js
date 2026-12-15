// Finds the product on a store page and shows a drawer to check it before saving.
(() => {
  if (window.__addToWardrobe) return;

  // --- Store-specific selectors. Anything missing falls back to page metadata.
  const STORES = [
    {
      host: /(^|\.)myntra\.com$/,
      brand: "h1.pdp-title",
      name: "h1.pdp-name",
      price: ".pdp-price strong, .pdp-price",
      images: ".image-grid-image",
    },
    {
      host: /(^|\.)ajio\.com$/,
      brand: ".brand-name",
      name: ".prod-name",
      price: ".prod-sp",
      images: ".zoom-wrap img, .img-container img, .image-slick-container img, .slick-slide img",
    },
    {
      host: /(^|\.)amazon\.[a-z.]+$/,
      brand: "#bylineInfo",
      name: "#productTitle",
      price: "#corePriceDisplay_desktop_feature_div .priceToPay, #corePrice_feature_div .a-offscreen",
      images: "#landingImage, #altImages li.imageThumbnail img",
    },
  ];
  const store = STORES.find((s) => s.host.test(location.hostname)) || {};

  const text = (selector) => (selector && document.querySelector(selector)?.textContent.replace(/\s+/g, " ").trim()) || "";
  const meta = (name) => document.querySelector(`meta[property="${name}"], meta[name="${name}"]`)?.content?.trim() || "";
  const list = (value) => (Array.isArray(value) ? value : value ? [value] : []);

  // --- Structured data most stores publish for search engines.
  function structuredProduct() {
    const queue = [];
    for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
      try { queue.push(JSON.parse(script.textContent)); } catch { /* malformed, skip */ }
    }
    const found = [];
    while (queue.length) {
      const node = queue.shift();
      if (Array.isArray(node)) { queue.push(...node); continue; }
      if (!node || typeof node !== "object") continue;
      if (list(node["@type"]).some((t) => /^Product(Group)?$/.test(t))) found.push(node);
      else queue.push(...list(node["@graph"]), ...list(node.mainEntity));
    }
    // Single-page stores can leave the previous product's data behind.
    return found.find((p) => {
      const link = p.url || list(p.offers)[0]?.url;
      if (!link) return true;
      try { return new URL(link, location.href).pathname === location.pathname; } catch { return true; }
    }) || null;
  }

  // --- Images
  function fullSize(raw) {
    if (!raw) return null;
    let url;
    try { url = new URL(raw, location.href); } catch { return null; }
    if (!/^https?:$/.test(url.protocol)) return null;
    let href = url.href;
    if (/myntassets\.com$/.test(url.hostname)) {
      const at = href.search(/\/(?:v\d+\/)?assets\/images\//);
      if (at > 0) href = `${url.origin}/h_1440,q_90,w_1080${href.slice(at)}`;
    } else if (/(media-amazon|ssl-images-amazon)\.com$/.test(url.hostname)) {
      href = href.replace(/\._[^/]+_(?=\.\w+$)/, "");
    } else if (/ajio\.com$/.test(url.hostname)) {
      href = href.replace(/-\d+Wx\d+H-/, "-1117Wx1400H-");
    } else if (/flixcart\.com$/.test(url.hostname)) {
      href = href.replace(/\/image\/\d+\/\d+\//, "/image/832/832/");
    } else if (/\/cdn\/shop\/|cdn\.shopify\.com/.test(href)) {
      url.searchParams.delete("width");
      url.searchParams.delete("height");
      href = url.href.replace(/_(?:\d+x\d*|x\d+|small|medium|large|grande)(?=\.\w+(?:\?|$))/, "");
    }
    return href;
  }

  function sourceOf(el) {
    if (el.tagName !== "IMG") {
      return getComputedStyle(el).backgroundImage.match(/url\(["']?(.+?)["']?\)/)?.[1];
    }
    if (el.dataset.oldHires) return el.dataset.oldHires;
    const widest = (el.srcset || "").split(/,\s+/)
      .map((part) => part.trim().split(/\s+/))
      .filter(([src]) => src)
      .sort((a, b) => parseFloat(b[1] || 0) - parseFloat(a[1] || 0))[0];
    return widest?.[0] || el.currentSrc || el.src;
  }

  const SKIP = "header, footer, nav, [class*='recommend' i], [class*='similar' i], [class*='related' i], [class*='carousel-products' i], [class*='logo' i]";

  function pagePhotos() {
    return [...document.images]
      .filter((img) => {
        const box = img.getBoundingClientRect();
        const ratio = img.naturalWidth / img.naturalHeight;
        return img.naturalWidth >= 300 && img.naturalHeight >= 300 && ratio > 0.4 && ratio < 1.35
          && box.width >= 120 && !img.closest(SKIP);
      })
      .sort((a, b) => {
        const area = (el) => { const r = el.getBoundingClientRect(); return r.width * r.height; };
        return area(b) - area(a);
      });
  }

  function findImages(product) {
    const raw = [
      ...(store.images ? [...document.querySelectorAll(store.images)].map(sourceOf) : []),
      ...list(product?.image).map((i) => (typeof i === "string" ? i : i?.url || i?.contentUrl)),
      ...pagePhotos().map(sourceOf),
      meta("og:image"),
    ];
    const urls = raw.flatMap((src) => {
      const large = fullSize(src);
      if (!large) return [];
      const shown = new URL(src, location.href).href;
      return shown === large ? [large] : [large, shown];
    });
    return [...new Set(urls)].slice(0, 24); // real sizes are checked in the drawer
  }

  // --- Product details
  function findPrice(product) {
    const shown = text(store.price).match(/(?:₹|Rs\.?|INR|\$|£|€)\s?[\d.,]*\d/);
    if (shown) return shown[0];
    const offers = list(product?.offers).flatMap((o) => [o, ...list(o?.offers)]);
    const offer = offers.find((o) => o?.price || o?.lowPrice);
    const amount = offer?.price || offer?.lowPrice || meta("product:price:amount") || meta("og:price:amount");
    if (!amount) return "";
    const currency = offer?.priceCurrency || meta("product:price:currency") || meta("og:price:currency") || "INR";
    const sign = { INR: "₹", USD: "$", GBP: "£", EUR: "€" }[currency] || `${currency} `;
    return `${sign}${amount}`;
  }

  function readPage() {
    const product = structuredProduct();
    const site = location.hostname.replace(/^www\d*\./, "").split(".")[0];
    const brand = (text(store.brand) || product?.brand?.name || (typeof product?.brand === "string" ? product.brand : "") || meta("og:site_name") || site)
      .replace(/^(?:Visit the|Brand:)\s*/i, "").replace(/\s+Store$/i, "");
    let name = text(store.name) || product?.name || text("h1") || meta("og:title") || document.title.split(/[|–]/)[0].trim();
    if (text(store.brand) && !name.toLowerCase().startsWith(brand.toLowerCase())) name = `${brand} ${name}`;
    return { title: name.slice(0, 300), brand: brand.slice(0, 100), price: findPrice(product), images: findImages(product) };
  }

  const looksLikeProduct = () =>
    Boolean(text(store.name) || structuredProduct() || /product/i.test(meta("og:type")));

  // --- Interface, isolated from the store's own styles.
  const host = document.createElement("div");
  host.style.cssText = "all:initial;position:fixed;z-index:2147483647";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `
    <style>
      * { box-sizing: border-box; margin: 0; font-family: "Quicksand", "Nunito", system-ui, sans-serif; }
      [hidden] { display: none !important; }
      button { cursor: pointer; font-size: inherit; font-weight: 700; color: inherit; border: 0; background: none; }
      button:focus-visible, input:focus-visible { outline: 3px solid #b33973; outline-offset: 2px; }
      .launch { position: fixed; right: 22px; bottom: 22px; display: flex; align-items: center; gap: 9px; padding: 12px 20px;
        border-radius: 999px; background: #cf4a89; color: #fff; font-size: 15px; box-shadow: 0 8px 26px rgba(150, 40, 95, .4); transition: transform .15s, background .15s; }
      .launch:hover { background: #b33973; transform: translateY(-2px); }
      svg { width: 22px; height: 22px; fill: none; stroke: currentColor; stroke-width: 2.4; stroke-linecap: round; stroke-linejoin: round; }
      .drawer { position: fixed; top: 14px; right: 14px; bottom: 14px; width: min(384px, calc(100vw - 28px)); display: flex; flex-direction: column;
        overflow: hidden; border-radius: 24px; background: #fff; color: #572340; font-size: 15px; font-weight: 600; line-height: 1.4;
        box-shadow: 0 24px 70px rgba(90, 25, 60, .38); animation: in .28s cubic-bezier(.2, .8, .3, 1); }
      @keyframes in { from { opacity: 0; transform: translateX(40px); } }
      header { display: flex; align-items: center; gap: 10px; padding: 15px 16px; background: #fff0f6; }
      header b { flex: 1; font-size: 17px; }
      .mark { display: grid; place-items: center; width: 34px; height: 34px; border-radius: 11px; background: #cf4a89; color: #fff; }
      .studio { display: flex; align-items: center; gap: 6px; font-size: 13px; }
      .studio::before { content: ""; width: 9px; height: 9px; border-radius: 50%; background: #d99a00; }
      .studio[data-on="true"]::before { background: #0fa06e; }
      .studio[data-on="false"]::before { background: #d42d51; }
      .close { width: 32px; height: 32px; border-radius: 50%; background: #fff; font-size: 19px; line-height: 1; }
      .body { flex: 1; min-height: 0; overflow-y: auto; display: grid; align-content: start; gap: 14px; padding: 16px; }
      .preview { position: relative; height: 290px; border-radius: 18px; overflow: hidden; background: #fff5f9; }
      .preview img { width: 100%; height: 100%; object-fit: contain; display: block; }
      .size { position: absolute; left: 10px; bottom: 10px; padding: 4px 12px; border-radius: 999px; background: #fff3d6; color: #8f5a00; font-size: 13px; }
      .photos { display: flex; min-height: 88px; gap: 8px; overflow-x: auto; padding: 3px; }
      .photos button { flex: none; width: 54px; height: 70px; padding: 0; overflow: hidden; border-radius: 11px; background: #fff5f9; box-shadow: 0 0 0 1.5px #f5cfe0; }
      .photos button[aria-pressed="true"] { box-shadow: 0 0 0 3px #cf4a89; }
      .photos img { width: 100%; height: 100%; object-fit: cover; display: block; }
      .types { display: flex; padding: 4px; border-radius: 999px; background: #ffe6f1; }
      .types button { flex: 1; padding: 9px 4px; border-radius: 999px; color: #8a4a6b; transition: background .15s; }
      .types button[aria-pressed="true"] { background: #cf4a89; color: #fff; }
      .why { margin-top: 6px; min-height: 19px; font-size: 13px; color: #8a4a6b; }
      .why[data-check="true"] { color: #8f5a00; }
      label { display: grid; gap: 5px; font-size: 14px; }
      input { width: 100%; padding: 10px 13px; border: 1.5px solid #f5cfe0; border-radius: 12px; background: #fff5f9; color: #572340; font-size: 15px; font-weight: 600; }
      footer { display: grid; gap: 10px; padding: 14px 16px 16px; border-top: 1px solid #f5cfe0; }
      .note { padding: 10px 14px; border-radius: 12px; background: #fff0f6; font-size: 14px; }
      .note[data-kind="bad"] { background: #ffe9ee; color: #b3203f; }
      .note[data-kind="good"] { background: #e4f7ef; color: #0a6b4b; }
      .actions { display: flex; gap: 10px; }
      .actions button { flex: 1; padding: 12px 8px; border-radius: 999px; }
      .save { flex: 1.4 !important; background: #cf4a89; color: #fff; }
      .save:hover:not(:disabled) { background: #b33973; }
      .save:disabled { opacity: .55; cursor: default; }
      .go { box-shadow: inset 0 0 0 1.5px #e9a8c6; }
      .go:hover { background: #ffe6f1; }
      @media (prefers-reduced-motion: reduce) { .drawer { animation: none; } }
    </style>
    <button class="launch"><svg viewBox="0 0 32 32" aria-hidden="true"><path d="M13.5 9.5a2.5 2.5 0 1 1 3.2 2.4c-.5.2-.7.6-.7 1.200v1.700l9.500 5.900c1.300.8.7 2.800-.8 2.800H7.300c-1.500 0-2.100-2-.8-2.800L16 14.800"/></svg>Add to Wardrobe</button>
    <div class="drawer" role="dialog" aria-label="Add to Wardrobe" hidden>
      <header>
        <span class="mark"><svg viewBox="0 0 32 32" aria-hidden="true"><path d="M13.500 9.500a2.500 2.500 0 1 1 3.200 2.400c-.5.2-.7.6-.7 1.200v1.700l9.500 5.900c1.300.8.7 2.800-.8 2.800H7.300c-1.500 0-2.100-2-.8-2.800L16 14.800"/></svg></span>
        <b>Add to Wardrobe</b>
        <span class="studio">Checking…</span>
        <button class="close" aria-label="Close">×</button>
      </header>
      <div class="body">
        <div class="preview"><img alt="Photo that will be saved"><span class="size" hidden></span></div>
        <div class="photos" role="group" aria-label="Choose a photo that shows the whole garment"></div>
        <div>
          <div class="types" role="group" aria-label="Type">
            <button data-type="upper">Upper</button>
            <button data-type="lower">Lower</button>
            <button data-type="overall">Overall</button>
          </div>
          <p class="why" role="status"></p>
        </div>
        <label>Title <input class="title" maxlength="300"></label>
        <label>Price <input class="price" maxlength="40"></label>
      </div>
      <footer>
        <p class="note" role="status" hidden></p>
        <div class="actions">
          <button class="go">Open Studio</button>
          <button class="save">Save to Wardrobe</button>
        </div>
      </footer>
    </div>`;
  const $ = (selector) => root.querySelector(selector);
  const TYPE_NAMES = { upper: "a top", lower: "a bottom", overall: "a full outfit" };
  const MIN_SIDE = 240; // the studio refuses anything smaller
  let page = null;
  let chosen = null;    // { url, width, height }
  let type = null;
  let typeIsMine = false; // you picked it, so detection must not change it
  let saved = false;
  let check = 0;        // ignores answers that arrive after another photo was picked

  async function ask(message) {
    try {
      return await chrome.runtime.sendMessage(message);
    } catch {
      return { ok: false, error: "The extension was updated. Refresh this page and try again." };
    }
  }

  function say(message, kind = "") {
    $(".note").hidden = !message;
    $(".note").textContent = message;
    $(".note").dataset.kind = kind;
  }

  function setType(value, why = "", needsCheck = false) {
    type = value;
    root.querySelectorAll(".types button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.type === value)));
    $(".why").textContent = why;
    $(".why").dataset.check = String(needsCheck);
    updateSave();
  }

  function updateSave(label) {
    $(".save").disabled = !chosen || !type || saved || Boolean(label);
    $(".save").textContent = label || (saved ? "Saved ✓" : "Save to Wardrobe");
  }

  async function detect() {
    if (typeIsMine || !chosen) return;
    const mine = ++check;
    setType(null, "Working out the type…");
    const reply = await ask({ type: "inspect", garment: { image_url: chosen.url, title: $(".title").value, source_url: location.href } });
    if (mine !== check || typeIsMine) return;
    if (!reply?.ok) {
      setType(null, "Choose the type yourself.", true);
      if (reply?.offline) showStudio(false);
      else say(reply?.error || "", "bad");
      return;
    }
    setType(reply.category, reply.sure ? `Detected: ${reply.reason}` : "Best guess. Please check it.", !reply.sure);
  }

  function choose(photo, button) {
    chosen = photo;
    saved = false;
    say("");
    $(".preview img").src = photo.url;
    const small = Math.min(photo.width, photo.height) < 480;
    $(".size").hidden = !small;
    $(".size").textContent = `Low-res photo (${photo.width}×${photo.height})`;
    root.querySelectorAll(".photos button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    updateSave();
    detect();
  }

  /** Load a candidate to learn its real size; store pages are full of thumbnails. */
  function measure(url) {
    return new Promise((resolve) => {
      const img = new Image();
      const giveUp = setTimeout(() => resolve(null), 8000);
      img.onload = () => { clearTimeout(giveUp); resolve({ url, width: img.naturalWidth, height: img.naturalHeight }); };
      img.onerror = () => { clearTimeout(giveUp); resolve(null); };
      img.src = url;
    });
  }

  async function showPhotos(urls) {
    const opened = page;
    const photos = (await Promise.all(urls.map(measure)))
      .filter((p) => p && Math.min(p.width, p.height) >= MIN_SIDE && p.width / p.height < 1.6);
    if (opened !== page) return;
    const best = Math.max(0, ...photos.map((p) => p.height));
    const sharp = photos.filter((p) => p.height >= best * 0.5).slice(0, 10);
    const buttons = sharp.map((photo, i) => {
      const button = document.createElement("button");
      const img = document.createElement("img");
      img.src = photo.url;
      img.alt = `Photo ${i + 1}`;
      button.append(img);
      button.onclick = () => choose(photo, button);
      return button;
    });
    $(".photos").replaceChildren(...buttons);
    $(".photos").hidden = buttons.length < 2;
    if (buttons.length) buttons[0].click();
    else {
      setType(null);
      say("No large product photo found. Open the product's main photo, then reopen this.", "bad");
    }
  }

  function showStudio(on) {
    $(".studio").dataset.on = String(on);
    $(".studio").textContent = on ? "Studio on" : "Studio off";
    if (!on) say("Your studio isn't running. Start it with start_studio.bat, then save.", "bad");
  }

  function open() {
    if (!host.isConnected) document.documentElement.append(host);
    page = readPage();
    Object.assign($(".title"), { value: page.title });
    Object.assign($(".price"), { value: page.price });
    chosen = null;
    typeIsMine = false;
    saved = false;
    check++;
    $(".preview img").removeAttribute("src");
    $(".size").hidden = true;
    $(".photos").replaceChildren();
    say("");
    setType(null, "Looking for photos…");
    $(".drawer").hidden = false;
    $(".launch").hidden = true;
    $(".close").focus();
    ask({ type: "status" }).then((reply) => showStudio(Boolean(reply?.ok)));
    showPhotos(page.images);
  }

  function close() {
    page = null;
    $(".drawer").hidden = true;
    $(".launch").hidden = !looksLikeProduct();
  }

  async function save() {
    if (!chosen || !type || saved) return;
    updateSave("Saving…");
    say("");
    const reply = await ask({
      type: "clip",
      garment: {
        title: $(".title").value.trim() || page.title,
        brand: page.brand,
        price: $(".price").value.trim(),
        image_url: chosen.url,
        source_url: location.href,
        category: type,
        category_confirmed: true, // you saw the type and could change it
      },
    });
    saved = Boolean(reply?.ok);
    updateSave();
    if (saved) {
      showStudio(true);
      say(`Saved as ${TYPE_NAMES[reply.category]}. Open the studio to try it on.`, "good");
    } else {
      if (reply?.offline) showStudio(false);
      else say(reply?.error || "Something went wrong. Please try again.", "bad");
    }
  }

  $(".launch").onclick = open;
  $(".close").onclick = close;
  $(".save").onclick = save;
  $(".go").onclick = async () => {
    const reply = await ask({ type: "open-studio" });
    if (!reply?.ok) showStudio(false);
  };
  root.querySelectorAll(".types button").forEach((button) => {
    button.onclick = () => {
      typeIsMine = true;
      saved = false;
      setType(button.dataset.type, "Your choice");
    };
  });
  for (const event of ["keydown", "keyup", "keypress"]) {
    // Keep typing in here from triggering the store's own shortcuts.
    host.addEventListener(event, (e) => {
      e.stopPropagation();
      if (event === "keydown" && e.key === "Escape") close();
    });
  }

  // Stores change products without reloading, so keep checking the address.
  let lastUrl = "";
  function refresh() {
    if (location.href !== lastUrl) {
      lastUrl = location.href;
      page = null;
      $(".drawer").hidden = true;
    }
    if (!$(".drawer").hidden) return;
    const show = looksLikeProduct();
    $(".launch").hidden = !show;
    if (show && !host.isConnected) document.documentElement.append(host);
  }
  refresh();
  setInterval(refresh, 1500);

  window.__addToWardrobe = { open, readPage };
})();
