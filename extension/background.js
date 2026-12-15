// Talks to the local studio on behalf of store pages. Pages themselves are not
// allowed to call it, so every request goes through here.
const STUDIO = "http://127.0.0.1:8000";

async function call(path, body) {
  let reply;
  try {
    reply = await fetch(STUDIO + path, body && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    return { ok: false, offline: true, error: "Your studio isn't running. Open start_studio.bat first." };
  }
  const data = await reply.json().catch(() => ({}));
  if (reply.ok) return { ...data, ok: true };
  return { ok: false, error: typeof data.detail === "string" ? data.detail : "The studio couldn't do that. Please try again." };
}

/** Bring the studio tab forward, or open one. */
async function openStudio() {
  const status = await call("/status");
  if (!status.ok) return status;
  const [tab] = await chrome.tabs.query({ url: `${STUDIO}/*` });
  if (tab) {
    await chrome.tabs.update(tab.id, { active: true });
    await chrome.windows.update(tab.windowId, { focused: true });
  } else {
    await chrome.tabs.create({ url: `${STUDIO}/` });
  }
  return { ok: true };
}

const ACTIONS = {
  status: () => call("/status"),
  inspect: ({ garment }) => call("/wardrobe/inspect", garment),
  clip: ({ garment }) => call("/wardrobe/clip", garment),
  "open-studio": openStudio,
};

chrome.runtime.onMessage.addListener((message, _sender, respond) => {
  const action = ACTIONS[message?.type];
  if (!action) return false;
  action(message).then(respond, (error) => respond({ ok: false, error: error.message }));
  return true; // keeps the channel open for the async reply
});

// Toolbar button: works on any store, including ones not listed in the manifest.
chrome.action.onClicked.addListener(async (tab) => {
  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content.js"] });
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => window.__addToWardrobe?.open(),
    });
  } catch (error) {
    console.warn("This page can't be clipped:", error.message);
    openStudio(); // a blank tab or the studio itself: just go there
  }
});
