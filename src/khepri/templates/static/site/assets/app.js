/**
 * Khepri-KB GitHub Pages client behavior:
 *  - Dark / light theme toggle with localStorage persistence
 *  - Mermaid v11 rendering + theme-aware re-render
 *  - One-click code block copy buttons
 *  - Sticky "On this page" TOC scrollspy
 *  - Click-to-zoom figure lightbox modal
 */

const THEME_STORAGE_KEY = "khepri-kb-theme";
const MERMAID_CDN_URL = "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";

let mermaidModule = null;

function getCurrentTheme() {
  return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
}

function getMermaidConfig(theme) {
  if (theme === "light") {
    return {
      startOnLoad: false,
      securityLevel: "strict",
      theme: "base",
      fontFamily: "Inter, -apple-system, BlinkMacSystemFont, sans-serif",
      themeVariables: {
        darkMode: false,
        background: "#ffffff",
        primaryColor: "#eff6ff",
        primaryTextColor: "#0f172a",
        primaryBorderColor: "#2563eb",
        secondaryColor: "#f1f5f9",
        secondaryTextColor: "#0f172a",
        secondaryBorderColor: "#cbd5e1",
        tertiaryColor: "#f8fafc",
        tertiaryTextColor: "#334155",
        tertiaryBorderColor: "#cbd5e1",
        lineColor: "#0891b2",
        textColor: "#0f172a",
        mainBkg: "#eff6ff",
        nodeBorder: "#2563eb",
        clusterBkg: "#f8fafc",
        clusterBorder: "#cbd5e1",
        edgeLabelBackground: "#ffffff",
      },
    };
  }

  return {
    startOnLoad: false,
    securityLevel: "strict",
    theme: "base",
    fontFamily: "Inter, -apple-system, BlinkMacSystemFont, sans-serif",
    themeVariables: {
      darkMode: true,
      background: "#161b22",
      primaryColor: "#1c2432",
      primaryTextColor: "#f0f6fc",
      primaryBorderColor: "#39c5cf",
      secondaryColor: "#131922",
      secondaryTextColor: "#c9d1d9",
      secondaryBorderColor: "#30363d",
      tertiaryColor: "#0f151e",
      tertiaryTextColor: "#c9d1d9",
      tertiaryBorderColor: "#30363d",
      lineColor: "#58a6ff",
      textColor: "#f0f6fc",
      mainBkg: "#1c2432",
      nodeBorder: "#39c5cf",
      clusterBkg: "#11161f",
      clusterBorder: "#30363d",
      edgeLabelBackground: "#161b22",
    },
  };
}

async function loadMermaid() {
  if (mermaidModule) {
    return mermaidModule;
  }
  const mod = await import(MERMAID_CDN_URL);
  mermaidModule = mod.default || mod;
  return mermaidModule;
}

async function renderMermaidDiagrams(theme) {
  const nodes = Array.from(document.querySelectorAll("pre.mermaid"));
  if (nodes.length === 0) {
    return;
  }

  try {
    const mermaid = await loadMermaid();
    mermaid.initialize(getMermaidConfig(theme));

    for (const node of nodes) {
      const source = node.dataset.mermaid || node.textContent || "";
      node.removeAttribute("data-processed");
      node.textContent = source;
    }

    await mermaid.run({ nodes });
  } catch (err) {
    // Graceful degradation: original Mermaid source stays readable inside <pre>
    console.warn("Mermaid rendering unavailable:", err);
  }
}

function updateThemeUI(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  const metaTheme = document.querySelector('meta[name="theme-color"]');
  if (metaTheme) {
    metaTheme.setAttribute("content", theme === "light" ? "#f8fafc" : "#0d1117");
  }
  const toggleBtn = document.getElementById("theme-toggle");
  if (toggleBtn) {
    toggleBtn.setAttribute(
      "aria-label",
      theme === "light" ? "Switch to dark theme" : "Switch to light theme"
    );
  }
}

function initThemeToggle() {
  const toggleBtn = document.getElementById("theme-toggle");
  const initialTheme = getCurrentTheme();
  updateThemeUI(initialTheme);

  if (!toggleBtn) {
    return;
  }

  toggleBtn.addEventListener("click", () => {
    const nextTheme = getCurrentTheme() === "dark" ? "light" : "dark";
    updateThemeUI(nextTheme);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, nextTheme);
    } catch (_) {}
    renderMermaidDiagrams(nextTheme);
  });
}

function initCopyButtons() {
  const buttons = document.querySelectorAll(".copy-btn");
  for (const btn of buttons) {
    btn.addEventListener("click", async () => {
      const codeBlock = btn.closest(".code-block");
      const codeEl = codeBlock ? codeBlock.querySelector("pre code") : null;
      if (!codeEl) {
        return;
      }

      const text = codeEl.textContent || "";
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
        } else {
          const ta = document.createElement("textarea");
          ta.value = text;
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          document.body.removeChild(ta);
        }
        btn.textContent = "Copied";
        btn.classList.add("is-copied");
        window.setTimeout(() => {
          btn.textContent = "Copy";
          btn.classList.remove("is-copied");
        }, 1800);
      } catch (_) {
        btn.textContent = "Failed";
        window.setTimeout(() => {
          btn.textContent = "Copy";
        }, 1800);
      }
    });
  }
}

function initScrollSpy() {
  const tocLinks = Array.from(document.querySelectorAll(".toc-link"));
  if (tocLinks.length === 0) {
    return;
  }

  const linkById = new Map();
  const headings = [];

  for (const link of tocLinks) {
    const href = link.getAttribute("href") || "";
    if (!href.startsWith("#")) {
      continue;
    }
    const id = href.slice(1);
    const target = document.getElementById(id);
    if (target) {
      linkById.set(id, link);
      headings.push(target);
    }
  }

  if (headings.length === 0) {
    return;
  }

  const setActive = (id) => {
    for (const [key, link] of linkById.entries()) {
      link.classList.toggle("is-active", key === id);
    }
  };

  setActive(headings[0].id);

  const visible = new Set();
  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          visible.add(entry.target.id);
        } else {
          visible.delete(entry.target.id);
        }
      }

      if (visible.size > 0) {
        for (const h of headings) {
          if (visible.has(h.id)) {
            setActive(h.id);
            return;
          }
        }
      }

      // Fallback: pick the last heading scrolled above the header offset
      let current = headings[0].id;
      for (const h of headings) {
        if (h.getBoundingClientRect().top <= 130) {
          current = h.id;
        }
      }
      setActive(current);
    },
    {
      rootMargin: "-76px 0px -65% 0px",
      threshold: 0,
    }
  );

  for (const h of headings) {
    observer.observe(h);
  }

  // Close mobile TOC after jumping to a section
  const mobileToc = document.querySelector(".mobile-toc");
  if (mobileToc) {
    mobileToc.addEventListener("click", (event) => {
      if (event.target instanceof HTMLAnchorElement) {
        mobileToc.removeAttribute("open");
      }
    });
  }
}

function initLightbox() {
  const lightbox = document.getElementById("lightbox");
  const lightboxImg = document.getElementById("lightbox-img");
  const lightboxCaption = document.getElementById("lightbox-caption");
  if (!lightbox || !lightboxImg || !lightboxCaption) {
    return;
  }

  let lastTrigger = null;

  const openLightbox = (src, alt, trigger) => {
    lastTrigger = trigger;
    lightboxImg.src = src;
    lightboxImg.alt = alt;
    lightboxCaption.textContent = alt;
    lightbox.hidden = false;
    document.body.style.overflow = "hidden";
    const closeBtn = lightbox.querySelector(".lightbox-close");
    if (closeBtn instanceof HTMLElement) {
      closeBtn.focus();
    }
  };

  const closeLightbox = () => {
    if (lightbox.hidden) {
      return;
    }
    lightbox.hidden = true;
    lightboxImg.src = "";
    document.body.style.overflow = "";
    if (lastTrigger instanceof HTMLElement) {
      lastTrigger.focus();
    }
    lastTrigger = null;
  };

  const triggers = document.querySelectorAll(".figure-trigger");
  for (const trigger of triggers) {
    trigger.addEventListener("click", () => {
      const src = trigger.getAttribute("data-lightbox-src") || "";
      const alt = trigger.getAttribute("data-lightbox-alt") || "";
      if (src) {
        openLightbox(src, alt, trigger);
      }
    });
  }

  lightbox.addEventListener("click", (event) => {
    const target = event.target;
    if (target instanceof Element && target.closest("[data-lightbox-close]")) {
      closeLightbox();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !lightbox.hidden) {
      closeLightbox();
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  initThemeToggle();
  initCopyButtons();
  initScrollSpy();
  initLightbox();
  renderMermaidDiagrams(getCurrentTheme());
});
