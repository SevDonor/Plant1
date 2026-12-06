/**
 * A.Plant <-> Island Tri-Sync Client Module (with hot-reloadable external CSS & Glow-Up)
 * Nhúng <script src="aplant-sync.js"></script> cuối Island/src/index.html để đồng bộ.
 */
(function () {
  const BRIDGE_URL = "http://127.0.0.1:18420";
  const THEME_STYLE_ID = "aplantExternalTheme";
  const THEME_VARS = [
    "--aplant-eye",
    "--aplant-glow",
    "--aplant-aurora-l",
    "--aplant-aurora-m",
    "--aplant-aurora-r",
    "--aplant-glow-int",
  ];

  let lastSpeech = "";
  let lastLiveKey = "";
  let lastCssVer = 0;
  let lastGlowUpSeq = -1;
  let cssFetching = false;
  let glowUpTimer = null;
  let syncActive = false;
  let savedPetType = "island";

  function clearEyeTransform() {
    ["mascotEyes", "miniPetFace", "hdrPetFace"].forEach((id) => {
      const el = document.getElementById(id);
      if (el && el.style.transform) el.style.transform = "";
    });
  }

  async function ensureExternalCss(ver) {
    if (!ver || ver === lastCssVer || cssFetching) return;
    cssFetching = true;
    try {
      const res = await fetch(`${BRIDGE_URL}/island-theme.css?v=${ver}`, { cache: "no-store" });
      if (!res.ok) return;
      const cssText = await res.text();
      let styleEl = document.getElementById(THEME_STYLE_ID);
      if (!styleEl) {
        styleEl = document.createElement("style");
        styleEl.id = THEME_STYLE_ID;
        document.head.appendChild(styleEl);
      }
      styleEl.textContent = cssText;
      lastCssVer = ver;
    } catch (_) {
    } finally {
      cssFetching = false;
    }
  }

  function applyThemeVars(mn, theme) {
    if (!mn || !theme) return;
    mn.classList.add("aplant-themed");
    mn.style.setProperty("--aplant-eye", theme.eye_color || "#FFFFFF");
    mn.style.setProperty("--aplant-glow", theme.glow_color || "#38BDF8");
    mn.style.setProperty("--aplant-aurora-l", theme.aurora_left || "#14B8FF");
    mn.style.setProperty("--aplant-aurora-m", theme.aurora_mid || "#2563EB");
    mn.style.setProperty("--aplant-aurora-r", theme.aurora_right || "#6D28D9");
    mn.style.setProperty("--aplant-glow-int", String(theme.glow_intensity ?? 1.0));
  }

  function triggerGlowUp(mn) {
    if (!mn) return;
    clearTimeout(glowUpTimer);
    mn.classList.remove("aplant-glow-up");
    void mn.offsetWidth;
    mn.classList.add("aplant-glow-up");
    glowUpTimer = setTimeout(() => {
      mn.classList.remove("aplant-glow-up");
    }, 1000);
  }

  function clearThemeVars(mn) {
    if (!mn) return;
    clearTimeout(glowUpTimer);
    mn.classList.remove("aplant-themed", "aplant-glow-up");
    THEME_VARS.forEach((v) => mn.style.removeProperty(v));
  }

  function restoreIslandDefaults() {
    if (!syncActive) return;
    syncActive = false;
    window.__aplantSyncActive = false;
    window.__aplantLiveActivity = null;
    lastLiveKey = "";
    lastSpeech = "";
    lastGlowUpSeq = -1;

    const mn = document.getElementById("mn");
    if (mn) {
      const origPet =
        typeof settings !== "undefined" && settings && settings.petType
          ? settings.petType
          : savedPetType || "island";
      mn.dataset.pet = origPet;
      clearThemeVars(mn);
    }
    clearEyeTransform();

    if (typeof updateLiveActivityPill === "function") updateLiveActivityPill();
    if (typeof updatePetMood === "function") updatePetMood();
    if (
      typeof isExpanded !== "undefined" &&
      !isExpanded &&
      typeof getClosedState === "function" &&
      typeof showState === "function"
    ) {
      showState(getClosedState(), 0);
    }
  }

  function buildPlantLiveActivity(st) {
    const soil = Math.round(Number(st.soil_pct || 0));
    const temp = Number(st.temp_c || 0).toFixed(1);
    if (st.pump_phase === "PUMPING_3S") {
      return {
        kind: "plant-water",
        targetPage: "aplant",
        icon: "💧",
        text: `${Number(st.pump_remaining || 3).toFixed(1)}s`,
        title: "A.Plant đang tưới xung 3s · Bấm để mở A.Plant",
      };
    }
    if (st.pump_phase === "SOAKING_2S") {
      return {
        kind: "plant-water",
        targetPage: "aplant",
        icon: "⏳",
        text: "Ngấm",
        title: "A.Plant đang chờ ngấm nước · Bấm để mở A.Plant",
      };
    }
    if (st.pose_state === "UPSIDE_DOWN" || st.pose_state === "TIPPED_VERTICAL") {
      return {
        kind: "plant-danger",
        targetPage: "aplant",
        icon: "🚨",
        text: "Ngã",
        title: "Chậu cây bị ngã/lật! · Bấm để mở A.Plant",
      };
    }
    if (!st.tank_ok) {
      return {
        kind: "plant-danger",
        targetPage: "aplant",
        icon: "⚠️",
        text: "Cạn",
        title: "Bình nước A.Plant đã cạn · Bấm để mở A.Plant",
      };
    }
    if (st.theme && st.theme.badge_icon && st.theme.badge_text) {
      return {
        kind: "plant",
        targetPage: "aplant",
        icon: st.theme.badge_icon,
        text: st.theme.badge_text,
        title: `${st.theme.rule_name || "A.Plant"} · Đất ${soil}% · ${temp}°C`,
      };
    }
    return {
      kind: "plant",
      targetPage: "aplant",
      icon: "🌱",
      text: `${soil}%`,
      title: `A.Plant · Đất ${soil}% · ${temp}°C · Bấm để mở`,
    };
  }

  async function pollPlantState() {
    try {
      const res = await fetch(`${BRIDGE_URL}/state?src=notch`, { cache: "no-store" });
      if (!res.ok) throw new Error("offline");
      const st = await res.json();

      if (!st.sync_enabled) {
        restoreIslandDefaults();
        return;
      }

      if (st.theme_css_ver) {
        ensureExternalCss(Number(st.theme_css_ver));
      }

      const mn = document.getElementById("mn");
      const justEntered = !syncActive;
      if (justEntered) {
        savedPetType =
          (typeof settings !== "undefined" && settings && settings.petType) ||
          (mn && mn.dataset.pet) ||
          "island";
        syncActive = true;
        window.__aplantSyncActive = true;
      }

      if (mn && st.petType) mn.dataset.pet = st.petType;
      if (typeof applyMoodDOM === "function" && st.mood) {
        applyMoodDOM(st.mood);
      }

      if (mn && st.theme) {
        applyThemeVars(mn, st.theme);
        const seq = Number(st.theme.glow_up_seq || 0);
        if (lastGlowUpSeq === -1) {
          lastGlowUpSeq = seq;
          if (justEntered) triggerGlowUp(mn);
        } else if (seq !== lastGlowUpSeq) {
          lastGlowUpSeq = seq;
          if (st.theme.glow_up !== false && st.mood !== "sleep") {
            triggerGlowUp(mn);
          }
        }
      }

      if (st.mood === "sleep") {
        clearEyeTransform();
      } else {
        const dx = Number(st.dx || 0);
        const dy = Number(st.dy || 0);
        const look = `translate(${dx.toFixed(1)}px, ${dy.toFixed(1)}px)`;
        const hdrLook = `translate(${(dx * 0.55).toFixed(1)}px, ${(dy * 0.55).toFixed(1)}px)`;
        ["mascotEyes", "miniPetFace"].forEach((id) => {
          const el = document.getElementById(id);
          if (el) el.style.transform = look;
        });
        const hdr = document.getElementById("hdrPetFace");
        if (hdr) hdr.style.transform = hdrLook;
      }

      const liveAct = buildPlantLiveActivity(st);
      window.__aplantLiveActivity = liveAct;
      const liveKey = `${liveAct.kind}|${liveAct.icon}|${liveAct.text}`;

      if (
        (typeof isExpanded === "undefined" || !isExpanded) &&
        mn &&
        mn.dataset.s !== "pet" &&
        typeof showState === "function"
      ) {
        showState("pet", 0);
      }

      if (justEntered || liveKey !== lastLiveKey) {
        lastLiveKey = liveKey;
        if (typeof updateLiveActivityPill === "function") updateLiveActivityPill();
      }

      if (st.speech && st.speech !== lastSpeech) {
        lastSpeech = st.speech;
        if (typeof showPetBubble === "function") {
          showPetBubble(st.speech, 2600);
        }
      }
    } catch (_) {
      restoreIslandDefaults();
    }
  }

  window.aplantSendCommand = async function (cmd) {
    try {
      await fetch(`${BRIDGE_URL}/cmd`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cmd }),
      });
    } catch (_) {}
  };

  setInterval(pollPlantState, 180);
})();
