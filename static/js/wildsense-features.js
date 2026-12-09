/* WildSense Steps 5-10 Modular Frontend Features */
(function () {
  "use strict";

  let autoRefreshTimer = null;

  async function apiJson(url, options) {
    const res = await fetch(url, options || {});
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  function escapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function badgeClass(level) {
    const v = String(level || "").toLowerCase();
    if (v.startsWith("unknown") || v === "pending") return "ws-badge-neutral";
    if (v === "critical" || v === "high" || v === "offline" || v === "obstructed") return "ws-badge-crit";
    if (v === "warning" || v === "medium" || v === "blurry" || v === "fogged" || v === "dusty or dirty") return "ws-badge-warn";
    return "ws-badge-ok";
  }

  // -------------------------------------------------------------------------
  // Step 5 & 6: Health Alerts, Auto-Refresh & AI Health Monitoring
  // -------------------------------------------------------------------------
  async function loadAlerts() {
    const container = document.getElementById("ws-alerts-list");
    const adminHunterBox = document.getElementById("ws-admin-hunter-alerts");
    if (!container && !adminHunterBox) return;
    try {
      const alerts = await apiJson(`/api/alerts?_=${Date.now()}`);
      if (container) {
        if (!alerts.length) {
          container.innerHTML = '<p class="ws-v2-kpi-label">No active health alerts.</p>';
        } else {
          container.innerHTML = alerts
            .map(
              (a) => `
              <div class="ws-v2-card" style="display:flex;justify-content:space-between;align-items:center;gap:0.8rem;">
                <div style="display:flex;align-items:center;gap:0.75rem;">
                  ${a.photo_url ? `<a href="${escapeHtml(a.photo_url)}" target="_blank" rel="noopener"><img src="${escapeHtml(a.photo_url)}" alt="Alert capture" class="ws-alert-thumb"></a>` : ""}
                  <div>
                    <span class="ws-v2-badge ${badgeClass(a.severity)}">${escapeHtml(a.severity)}</span>
                    <strong style="margin-left:0.4rem;">${escapeHtml(a.camera_id || "Image Analysis")}</strong>:
                    <span>${escapeHtml(a.message)}</span>
                  </div>
                </div>
                <button type="button" class="ws-v2-btn ws-v2-btn-secondary" data-ack-alert="${a.id}">Acknowledge</button>
              </div>`
            )
            .join("");

          container.querySelectorAll("[data-ack-alert]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              await apiJson(`/api/alerts/${btn.getAttribute("data-ack-alert")}/acknowledge`, { method: "POST" });
              loadAlerts();
            });
          });
        }
      }

      if (adminHunterBox) {
        const hunterAlerts = alerts.filter((a) => a.alert_type === "potential_hunter_detected");
        if (!hunterAlerts.length) {
          adminHunterBox.innerHTML = '<p class="ws-v2-kpi-label">No unregistered person (hunter) alerts at this time.</p>';
        } else {
          adminHunterBox.innerHTML = hunterAlerts
            .map(
              (a) => `
              <div class="ws-worker-card" style="flex-direction:column;align-items:stretch;">
                ${a.photo_url ? `<a href="${escapeHtml(a.photo_url)}" target="_blank" rel="noopener"><img src="${escapeHtml(a.photo_url)}" alt="Unregistered person capture" style="width:100%;max-height:190px;object-fit:cover;border-radius:10px;border:1px solid rgba(248,113,113,0.55);"></a>` : ""}
                <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;">
                  <div>
                    <span class="ws-v2-badge ws-badge-crit">Potential Hunter</span>
                    <strong style="margin-left:0.35rem;">${escapeHtml(a.camera_id || "Image Analysis")}</strong>
                  </div>
                  <button type="button" class="ws-v2-btn ws-v2-btn-secondary" data-ack-hunter="${a.id}">Acknowledge</button>
                </div>
                <p style="font-size:0.83rem;margin:0;color:#fecaca;">${escapeHtml(a.message)}</p>
                <span style="font-size:0.75rem;color:#94a3b8;">${escapeHtml(a.created_at || "")}</span>
              </div>`
            )
            .join("");

          adminHunterBox.querySelectorAll("[data-ack-hunter]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              await apiJson(`/api/alerts/${btn.getAttribute("data-ack-hunter")}/acknowledge`, { method: "POST" });
              loadAlerts();
            });
          });
        }
      }
    } catch (err) {
      if (container) container.innerHTML = `<p>Unable to load alerts: ${escapeHtml(err.message)}</p>`;
      if (adminHunterBox) adminHunterBox.innerHTML = `<p>${escapeHtml(err.message)}</p>`;
    }
  }

  async function loadAIHealth() {
    const container = document.getElementById("ws-ai-health-grid");
    if (!container) return;
    try {
      const cameras = await apiJson("/api/cameras/health");
      if (!cameras.length) {
        container.innerHTML = "<p>No cameras registered yet.</p>";
        return;
      }
      container.innerHTML = cameras
        .map((c) => {
          const risk = c.predictive_maintenance || {};
          const anomaly = c.anomaly || {};
          return `
            <div class="ws-v2-card" style="display:flex;flex-direction:column;justify-content:space-between;gap:0.5rem;">
              <div>
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.6rem;gap:0.4rem;">
                  <strong>${escapeHtml(c.id)} — ${escapeHtml(c.zone)}</strong>
                  <span class="ws-v2-badge ${badgeClass(c.status)}">${escapeHtml(c.status)}</span>
                </div>
                <div style="display:grid;gap:0.35rem;font-size:0.85rem;margin-bottom:0.5rem;">
                  <div><strong>AI Lens:</strong> <span class="ws-v2-badge ${badgeClass(c.ai_lens_condition)}">${escapeHtml(c.ai_lens_condition)}</span></div>
                  <div><strong>Failure Risk:</strong> <span class="ws-v2-badge ${badgeClass(risk.risk_level)}">${escapeHtml(risk.risk_level || "Low")} (${risk.failure_risk_score ?? 0}%)</span></div>
                  <div><strong>Quality Trend:</strong> ${escapeHtml(anomaly.trend || "stable")}</div>
                  <div><strong>Battery:</strong> ${c.battery_percent != null ? `${escapeHtml(c.battery_percent)}%` : "N/A"} ${c.battery_voltage != null ? `(${escapeHtml(c.battery_voltage)}V)` : ""}</div>
                </div>
                <p style="font-size:0.83rem;color:#d1fae5;margin:0.4rem 0;line-height:1.4;">${escapeHtml(c.ai_explanation || "")}</p>
              </div>
              <div style="display:flex;gap:0.45rem;flex-wrap:wrap;">
                <button type="button" class="ws-v2-btn ws-v2-btn-secondary" data-heartbeat="${escapeHtml(c.id)}">Send Heartbeat</button>
              </div>
            </div>`;
        })
        .join("");

      container.querySelectorAll("[data-heartbeat]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const cid = btn.getAttribute("data-heartbeat");
          await apiJson(`/api/cameras/${encodeURIComponent(cid)}/heartbeat`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "Online" }),
          });
          loadAIHealth();
          loadAlerts();
        });
      });
    } catch (err) {
      container.innerHTML = `<p>Unable to load AI health: ${escapeHtml(err.message)}</p>`;
    }
  }


  // -------------------------------------------------------------------------
  // Lifecycle Form Sync & Hardware Auto-Detection (Battery, Voltage, MP)
  // -------------------------------------------------------------------------
  function setupLifecycleFormSync() {
    const form = document.getElementById("add-camera-form");
    if (!form) return;
    form.addEventListener("submit", () => {
      const camId = (document.getElementById("camera-id")?.value || "").trim();
      if (!camId) return;
      const payload = {
        manufacturer: (document.getElementById("camera-manufacturer")?.value || "").trim() || null,
        model: (document.getElementById("camera-model")?.value || "").trim() || null,
        serial_number: (document.getElementById("camera-serial")?.value || "").trim() || null,
        manufacture_year: document.getElementById("camera-mfg-year")?.value || null,
        purchase_date: document.getElementById("camera-purchase-date")?.value || null,
        warranty_duration_years: document.getElementById("camera-warranty-duration")?.value || null,
        warranty_expiry: document.getElementById("camera-warranty-expiry")?.value || null,
        installation_date: document.getElementById("camera-installation-date")?.value || null,
        last_maintenance_date: document.getElementById("camera-last-maintenance")?.value || null,
        next_maintenance_date: document.getElementById("camera-next-maintenance")?.value || null,
        camera_megapixels: (document.getElementById("camera-megapixels")?.value || "").trim() || null,
      };
      setTimeout(() => {
        apiJson(`/api/cameras/${encodeURIComponent(camId)}/lifecycle`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        })
          .then(() => loadLifecycleReminders())
          .catch(() => {});
      }, 650);
    });
  }

  function setupHardwareAutoDetect() {
    const btn = document.getElementById("ws-detect-hw-btn");
    const statusEl = document.getElementById("ws-hw-detect-status");
    const pctEl = document.getElementById("camera-battery-percent");
    const voltEl = document.getElementById("camera-battery-voltage");
    const mpEl = document.getElementById("camera-megapixels");

    const detect = async () => {
      const notes = [];
      if (typeof navigator.getBattery === "function") {
        try {
          const bat = await navigator.getBattery();
          const pct = Math.round((bat.level || 0) * 100);
          const estVolt = (3.0 + (bat.level || 0) * 1.2).toFixed(2);
          if (pctEl) pctEl.value = String(pct);
          if (voltEl) voltEl.value = estVolt;
          notes.push(`Battery: ${pct}% (~${estVolt}V)`);
        } catch (_) {}
      }
      try {
        const videoEl = document.getElementById("connected-camera-video");
        let track = videoEl && videoEl.srcObject ? videoEl.srcObject.getVideoTracks()[0] : null;
        let tempStream = null;
        if (!track && navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
          tempStream = await navigator.mediaDevices.getUserMedia({ video: true });
          track = tempStream.getVideoTracks()[0];
        }
        if (track && typeof track.getSettings === "function") {
          const s = track.getSettings();
          if (s.width && s.height && mpEl) {
            const mp = ((s.width * s.height) / 1000000).toFixed(2);
            mpEl.value = `${mp} MP (${s.width}x${s.height})`;
            notes.push(`Camera: ${mp} MP`);
          }
        }
        if (tempStream) {
          tempStream.getTracks().forEach((t) => t.stop());
        }
      } catch (_) {}

      if (statusEl) {
        statusEl.textContent = notes.length
          ? `Detected ${notes.join(" · ")}`
          : "Connect camera or allow browser permissions to auto-detect.";
      }
    };

    if (btn) {
      btn.addEventListener("click", detect);
    }
    detect();
  }

  function setupAutoRefresh() {
    const toggle = document.getElementById("ws-auto-refresh-toggle");
    if (!toggle) return;
    const apply = () => {
      if (autoRefreshTimer) {
        clearInterval(autoRefreshTimer);
        autoRefreshTimer = null;
      }
      if (toggle.checked) {
        autoRefreshTimer = setInterval(() => {
          loadAIHealth();
          loadAlerts();
          loadAnalyticsDashboard();
        }, 30000);
      }
    };
    toggle.addEventListener("change", apply);
    apply();
  }

  // -------------------------------------------------------------------------
  // Step 7: Lifecycle, Warranty & Maintenance
  // -------------------------------------------------------------------------
  function setupWarrantyAutoCalc() {
    const purchaseInput = document.getElementById("camera-purchase-date");
    const durationInput = document.getElementById("camera-warranty-duration");
    const expiryInput = document.getElementById("camera-warranty-expiry");
    if (!purchaseInput || !durationInput || !expiryInput) return;

    const recompute = () => {
      const pVal = purchaseInput.value;
      const years = parseFloat(durationInput.value);
      if (!pVal || isNaN(years) || years <= 0) return;
      const d = new Date(pVal + "T00:00:00");
      if (isNaN(d.getTime())) return;
      const whole = Math.floor(years);
      const extraDays = Math.round((years - whole) * 365.25);
      d.setFullYear(d.getFullYear() + whole);
      d.setDate(d.getDate() + extraDays);
      expiryInput.value = d.toISOString().slice(0, 10);
    };
    purchaseInput.addEventListener("change", recompute);
    durationInput.addEventListener("input", recompute);
  }

  async function loadLifecycleReminders() {
    const container = document.getElementById("ws-lifecycle-reminders");
    if (!container) return;
    try {
      const data = await apiJson("/api/lifecycle/reminders");
      const reminders = data.reminders || [];
      if (!reminders.length) {
        container.innerHTML = '<p class="ws-v2-kpi-label">No upcoming warranty or maintenance reminders.</p>';
        return;
      }
      container.innerHTML = reminders
        .map(
          (r) => `
          <div class="ws-v2-card">
            <span class="ws-v2-badge ${badgeClass(r.severity)}">${escapeHtml(r.type.replace(/_/g, " "))}</span>
            <span style="margin-left:0.5rem;">${escapeHtml(r.message)}</span>
          </div>`
        )
        .join("");
    } catch (err) {
      container.innerHTML = `<p>Unable to load reminders: ${escapeHtml(err.message)}</p>`;
    }
  }

  function setupMaintenanceForm() {
    const form = document.getElementById("ws-maintenance-form");
    if (!form) return;
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const cid = document.getElementById("ws-maint-camera-id").value.trim();
      const payload = {
        service_date: document.getElementById("ws-maint-date").value,
        service_type: document.getElementById("ws-maint-type").value,
        technician: document.getElementById("ws-maint-tech").value,
        cost: document.getElementById("ws-maint-cost").value,
        next_due_date: document.getElementById("ws-maint-next").value,
        notes: document.getElementById("ws-maint-notes").value,
      };
      const msg = document.getElementById("ws-maint-msg");
      try {
        await apiJson(`/api/cameras/${encodeURIComponent(cid)}/maintenance`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (msg) msg.textContent = "Maintenance record saved.";
        form.reset();
        loadLifecycleReminders();
        loadAnalyticsDashboard();
      } catch (err) {
        if (msg) msg.textContent = err.message;
      }
    });
  }

  // -------------------------------------------------------------------------
  // Step 8: Wildlife Detection, Species & Population Intelligence
  // -------------------------------------------------------------------------
  function renderSpeciesProfileCard(item, isSingleResult) {
    const countLabel = isSingleResult
      ? `Count in Image: <strong>${escapeHtml(item.count_in_image ?? 1)}</strong> | Network Sightings: <strong>${escapeHtml(item.recorded_population ?? 1)}</strong>`
      : `Recorded Sightings: <strong>${escapeHtml(item.count ?? 0)}</strong> | Cameras: ${escapeHtml((item.cameras || []).join(", ") || "—")}`;
    return `
      <div class="ws-v2-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;">
          <div>
            <strong style="font-size:1.05rem;">${escapeHtml(item.species)}</strong>
            <span style="font-style:italic;color:#a7f3d0;margin-left:0.4rem;">(${escapeHtml(item.scientific_name || "Unknown")})</span>
          </div>
          <span class="ws-v2-badge ws-badge-ok">${escapeHtml(item.conservation_status || "Not evaluated")}</span>
        </div>
        <p style="margin:0.45rem 0;font-size:0.86rem;">${countLabel}</p>
        <p style="margin:0.25rem 0;font-size:0.84rem;color:#d1fae5;"><strong>Global Population:</strong> ${escapeHtml(item.global_population || "Unknown")}</p>
        <p style="margin:0.25rem 0;font-size:0.84rem;color:#d1fae5;"><strong>Habitat:</strong> ${escapeHtml(item.habitat || "—")}</p>
        <p style="margin:0.25rem 0;font-size:0.84rem;color:#d1fae5;"><strong>Diet:</strong> ${escapeHtml(item.diet || "—")} | <strong>Activity:</strong> ${escapeHtml(item.activity_pattern || "—")}</p>
        <p style="margin:0.35rem 0 0;font-size:0.83rem;color:#bbf7d0;">${escapeHtml(item.notes || "")}</p>
      </div>`;
  }


  function goToWildlifeMonitoringWithCurrentImage() {
    const navLink = document.querySelector('a[href="#wildlife-monitoring"]');
    if (navLink) {
      navLink.click();
    } else {
      document.getElementById("wildlife-monitoring")?.scrollIntoView({ behavior: "smooth" });
    }
    const srcInput = document.getElementById("image-upload");
    const dstInput = document.getElementById("ws-wildlife-upload");
    const identifyForm = document.getElementById("ws-wildlife-identify-form");
    if (srcInput?.files?.length && dstInput && identifyForm) {
      try {
        const dt = new DataTransfer();
        dt.items.add(srcInput.files[0]);
        dstInput.files = dt.files;
        identifyForm.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
      } catch (_) {}
    }
  }


  // -------------------------------------------------------------------------
  // Registered Camera Duplicate Guard + Per-Device "Capture & Analyze"
  // -------------------------------------------------------------------------
  let knownRegisteredIds = new Set();
  const DEVICE_MAP_KEY = "wildsense_camera_device_map";

  function getSavedDeviceMap() {
    try {
      return JSON.parse(localStorage.getItem(DEVICE_MAP_KEY) || "{}") || {};
    } catch (_) {
      return {};
    }
  }

  function saveCameraDeviceBinding(camId, deviceId, deviceLabel) {
    if (!camId || (!deviceId && !deviceLabel)) return;
    const map = getSavedDeviceMap();
    map[String(camId).trim().toLowerCase()] = { deviceId: deviceId || "", label: deviceLabel || "" };
    try {
      localStorage.setItem(DEVICE_MAP_KEY, JSON.stringify(map));
    } catch (_) {}
  }

  async function getVideoInputsWithLabels() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return [];
    let devices = await navigator.mediaDevices.enumerateDevices();
    let videoInputs = devices.filter((d) => d.kind === "videoinput");
    if (videoInputs.length && videoInputs.every((d) => !d.label) && navigator.mediaDevices.getUserMedia) {
      try {
        const tmpStream = await navigator.mediaDevices.getUserMedia({ video: true });
        tmpStream.getTracks().forEach((t) => t.stop());
        devices = await navigator.mediaDevices.enumerateDevices();
        videoInputs = devices.filter((d) => d.kind === "videoinput");
      } catch (_) {}
    }
    return videoInputs;
  }

  function findMatchingPhysicalDevice(matchedCam, videoInputs) {
    if (!videoInputs.length) return null;
    const camId = String(matchedCam.id || "").trim().toLowerCase();
    const saved = getSavedDeviceMap()[camId];
    if (saved) {
      const bySaved = videoInputs.find(
        (d) =>
          (saved.deviceId && d.deviceId === saved.deviceId) ||
          (saved.label && d.label && d.label.toLowerCase() === saved.label.toLowerCase())
      );
      if (bySaved) return bySaved;
    }

    const tokens = [
      matchedCam.manufacturer,
      matchedCam.model,
      matchedCam.serial_number,
    ]
      .filter(Boolean)
      .map((t) => String(t).trim().toLowerCase())
      .filter((t) => t.length >= 2);

    for (const dev of videoInputs) {
      const lbl = String(dev.label || "").toLowerCase();
      if (!lbl) continue;
      if (tokens.some((tok) => lbl.includes(tok))) return dev;
      // Also match if Camera ID prefix (e.g. "HP" in HPMO2006) matches first brand word of device label
      const brandWord = lbl.split(/[\s(]+/)[0];
      if (brandWord.length >= 2 && camId.startsWith(brandWord)) return dev;
    }
    return null;
  }

  async function refreshKnownCameras() {
    try {
      const cams = await apiJson("/api/cameras");
      knownRegisteredIds = new Set(cams.map((c) => String(c.id || "").trim().toLowerCase()));
      updateDuplicateGuardUI();
    } catch (_) {}
  }

  function updateDuplicateGuardUI() {
    const idInput = document.getElementById("connected-camera-id");
    const regBtn = document.getElementById("register-connected-camera");
    const msgEl = document.getElementById("connected-camera-message");
    const wizardEl = document.getElementById("camera-health-wizard");
    if (!idInput || !regBtn) return;

    const cid = (idInput.value || "").trim();
    const isDup = cid && knownRegisteredIds.has(cid.toLowerCase());
    if (isDup) {
      regBtn.disabled = true;
      regBtn.title = "This camera is already registered";
      if (wizardEl) wizardEl.hidden = true;
      if (msgEl && !msgEl.textContent.includes("already registered")) {
        msgEl.textContent = `Camera ${cid} is already registered. Click "Start Selected Camera" and use "Capture and Analyze".`;
      }
    } else {
      regBtn.disabled = false;
      regBtn.title = "";
    }
  }

  function setupRegisteredCameraActions() {
    refreshKnownCameras();

    const regBtn = document.getElementById("register-connected-camera");
    const confirmBtn = document.getElementById("confirm-register-camera");
    const idInput = document.getElementById("connected-camera-id");
    const deviceSelect = document.getElementById("connected-device-select");
    const msgEl = document.getElementById("connected-camera-message");
    const wizardEl = document.getElementById("camera-health-wizard");

    if (idInput) {
      idInput.addEventListener("input", updateDuplicateGuardUI);
      idInput.addEventListener("change", updateDuplicateGuardUI);
    }

    const blockDuplicate = (e) => {
      const cid = (idInput?.value || "").trim();
      if (!cid) return false;
      if (knownRegisteredIds.has(cid.toLowerCase())) {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (wizardEl) wizardEl.hidden = true;
        if (msgEl) {
          msgEl.textContent = `Camera ${cid} is already registered. Use "Capture and Analyze" instead of registering again.`;
        }
        return true;
      }
      return false;
    };

    if (regBtn) regBtn.addEventListener("click", blockDuplicate, true);
    if (confirmBtn) {
      confirmBtn.addEventListener("click", (e) => {
        if (!blockDuplicate(e)) {
          const cid = (idInput?.value || "").trim();
          const opt = deviceSelect?.selectedOptions?.[0];
          if (cid && opt && opt.value) {
            saveCameraDeviceBinding(cid, opt.value, opt.textContent);
          }
          setTimeout(refreshKnownCameras, 800);
        }
      }, true);
    }

    const cameraList = document.getElementById("camera-list");
    if (!cameraList) return;

    const injectCaptureButtons = () => {
      cameraList.querySelectorAll(".camera-card").forEach((card) => {
        if (card.querySelector(".ws-capture-from-cam-btn")) return;
        const titleEl = card.querySelector("h3, h4, strong");
        const camId = (card.getAttribute("data-camera-id") || titleEl?.textContent || "").trim().split(/\s+/)[0];
        if (!camId) return;

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "ws-v2-btn ws-capture-from-cam-btn";
        btn.textContent = "📷 Capture & Analyze";
        btn.style.marginTop = "0.5rem";
        btn.addEventListener("click", async () => {
          let statusNote = card.querySelector(".ws-capture-note");
          if (!statusNote) {
            statusNote = document.createElement("p");
            statusNote.className = "ws-capture-note";
            statusNote.style.cssText = "font-size:0.8rem;color:#fcd34d;margin:0.35rem 0 0;";
            (card.querySelector(".camera-actions, .card-actions") || card).appendChild(statusNote);
          }

          try {
            const cams = await apiJson("/api/cameras");
            const matchedCam = cams.find((c) => String(c.id || "").trim().toLowerCase() === camId.toLowerCase());
            if (!matchedCam) {
              statusNote.textContent = `Camera ${camId} does not exist in registered cameras.`;
              return;
            }

            const videoInputs = await getVideoInputsWithLabels();
            if (!videoInputs.length) {
              statusNote.textContent = `No physical camera connected. Cannot open capture for ${camId}.`;
              return;
            }

            const matchedDevice = findMatchingPhysicalDevice(matchedCam, videoInputs);
            if (!matchedDevice) {
              const connectedNames = videoInputs.map((d) => d.label || "Unnamed Camera").join(", ");
              statusNote.textContent = `Camera ${camId} is not physically connected to this device (connected: ${connectedNames}).`;
              return;
            }

            statusNote.textContent = "";
            if (idInput) idInput.value = matchedCam.id;
            const zoneInput = document.getElementById("connected-camera-zone");
            if (zoneInput && matchedCam.zone) zoneInput.value = matchedCam.zone;

            const navLink = document.querySelector('a[href="#connected-camera-devices"]');
            if (navLink) navLink.click();
            else document.getElementById("connected-camera-devices")?.scrollIntoView({ behavior: "smooth" });

            updateDuplicateGuardUI();
            const detectBtn = document.getElementById("detect-connected-cameras");
            if (detectBtn) detectBtn.click();

            setTimeout(() => {
              if (deviceSelect && matchedDevice.deviceId) {
                for (const opt of deviceSelect.options) {
                  if (opt.value === matchedDevice.deviceId || (matchedDevice.label && opt.textContent.includes(matchedDevice.label))) {
                    deviceSelect.value = opt.value;
                    break;
                  }
                }
              }
            }, 500);

            if (msgEl) {
              msgEl.textContent = `Camera ${matchedCam.id} (${matchedDevice.label || "Connected"}) is already registered. Click "Start Selected Camera" then "Capture and Analyze".`;
            }
          } catch (err) {
            statusNote.textContent = err.message || "Unable to verify camera availability.";
          }
        });

        const actionsRow = card.querySelector(".camera-actions, .card-actions") || card;
        actionsRow.appendChild(btn);
      });
    };

    const observer = new MutationObserver(() => {
      injectCaptureButtons();
      refreshKnownCameras();
    });
    observer.observe(cameraList, { childList: true, subtree: true });
    injectCaptureButtons();
  }

  function setupGoToWildlifeButton() {
    const staticBtn = document.getElementById("ws-goto-wildlife-btn");
    if (staticBtn) {
      staticBtn.addEventListener("click", goToWildlifeMonitoringWithCurrentImage);
    }
    const previewArea = document.getElementById("preview-area");
    if (!previewArea) return;
    const observer = new MutationObserver(() => {
      const actions = previewArea.querySelector(".review-actions");
      if (actions && !actions.querySelector(".ws-inline-wildlife-btn")) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "ws-v2-btn ws-inline-wildlife-btn";
        btn.textContent = "🐾 Wildlife Monitoring ↗";
        btn.addEventListener("click", goToWildlifeMonitoringWithCurrentImage);
        actions.appendChild(btn);
      }
    });
    observer.observe(previewArea, { childList: true, subtree: true });
  }

  function setupWildlifeIdentifier() {
    const form = document.getElementById("ws-wildlife-identify-form");
    const resultBox = document.getElementById("ws-wildlife-identify-result");
    if (!form || !resultBox) return;
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fileInput = document.getElementById("ws-wildlife-upload");
      const file = fileInput?.files?.[0];
      if (!file) return;
      const fd = new FormData();
      fd.append("image", file, file.name);
      const camId = (document.getElementById("ws-wildlife-camera-id")?.value || "").trim();
      const hint = (document.getElementById("ws-wildlife-species-hint")?.value || "").trim();
      if (camId) fd.append("camera_id", camId);
      if (hint) fd.append("species_hint", hint);

      resultBox.innerHTML = "<p>Identifying wildlife species and population...</p>";
      try {
        const res = await apiJson("/api/wildlife/identify", { method: "POST", body: fd });
        const summary = res.species_summary || [];
        if (!summary.length) {
          resultBox.innerHTML = '<p class="ws-v2-kpi-label">No animals detected in this image above threshold. Try another photo or enter a Species Hint.</p>';
        } else {
          resultBox.innerHTML = summary.map((item) => renderSpeciesProfileCard(item, true)).join("");
        }
        loadWildlifeMonitoring();
        loadAnalyticsDashboard();
      } catch (err) {
        resultBox.innerHTML = `<p style="color:#fca5a5;">${escapeHtml(err.message)}</p>`;
      }
    });
  }

  async function loadWildlifeMonitoring() {
    const tableBody = document.getElementById("ws-wildlife-table-body");
    const cardsBox = document.getElementById("ws-wildlife-species-cards");
    const camFilter = document.getElementById("ws-wildlife-filter-camera");
    const spFilter = document.getElementById("ws-wildlife-filter-species");
    if (!tableBody) return;

    if (cardsBox) {
      try {
        const stats = await apiJson("/api/wildlife/stats");
        const details = stats.species_details || [];
        cardsBox.innerHTML = details.length
          ? details.map((d) => renderSpeciesProfileCard(d, false)).join("")
          : '<p class="ws-v2-kpi-label">No species recorded yet. Upload an image above to identify wildlife.</p>';
      } catch (_) {}
    }

    const params = new URLSearchParams();
    if (camFilter && camFilter.value.trim()) params.set("camera_id", camFilter.value.trim());
    if (spFilter && spFilter.value.trim()) params.set("species", spFilter.value.trim());

    try {
      const rows = await apiJson(`/api/wildlife/detections?${params.toString()}`);
      if (!rows.length) {
        tableBody.innerHTML = '<tr><td colspan="6">No wildlife detections match the filter.</td></tr>';
        return;
      }
      tableBody.innerHTML = rows
        .map((r) => {
          const prof = r.profile || {};
          return `
          <tr>
            <td>${escapeHtml(r.camera_id || "—")}</td>
            <td><strong>${escapeHtml(r.species)}</strong></td>
            <td style="font-style:italic;">${escapeHtml(prof.scientific_name || "—")}</td>
            <td>${escapeHtml(prof.conservation_status || "—")}</td>
            <td>${(Number(r.confidence || 0) * 100).toFixed(1)}%</td>
            <td>${escapeHtml(r.detected_at || "")}</td>
          </tr>`;
        })
        .join("");
    } catch (err) {
      tableBody.innerHTML = `<tr><td colspan="6">${escapeHtml(err.message)}</td></tr>`;
    }
  }

  // -------------------------------------------------------------------------
  // Step 9: Analytics & Reporting
  // -------------------------------------------------------------------------
  function renderBarList(containerId, items, labelKey, valueKey) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (!items || !items.length) {
      el.innerHTML = '<p class="ws-v2-kpi-label">No data available yet.</p>';
      return;
    }
    const maxVal = Math.max(1, ...items.map((i) => Number(i[valueKey] || 0)));
    el.innerHTML = items
      .map((i) => {
        const val = Number(i[valueKey] || 0);
        const pct = Math.round((val / maxVal) * 100);
        return `
          <div class="ws-v2-chart-bar-row">
            <span class="ws-v2-chart-bar-label" title="${escapeHtml(i[labelKey])}">${escapeHtml(i[labelKey])}</span>
            <div class="ws-v2-chart-bar-track">
              <div class="ws-v2-chart-bar-fill" style="width:${pct}%"></div>
            </div>
            <span>${val}</span>
          </div>`;
      })
      .join("");
  }

  async function loadAnalyticsDashboard() {
    const kpiContainer = document.getElementById("ws-analytics-kpis");
    if (!kpiContainer) return;
    try {
      const data = await apiJson("/api/analytics/dashboard");
      const m = data.metrics || {};
      const v = data.visualizations || {};
      kpiContainer.innerHTML = [
        ["Total Cameras", m.total_cameras ?? 0],
        ["Online", m.online_cameras ?? 0],
        ["Offline", m.offline_cameras ?? 0],
        ["Need Maintenance", m.cameras_requiring_maintenance ?? 0],
        ["Healthy Cameras", m.healthy_cameras ?? 0],
        ["Lens Issues", m.cameras_with_lens_issues ?? 0],
        ["Avg Quality Score", `${m.average_image_quality_score ?? 0}%`],
        ["Wildlife Detections", m.wildlife_detections ?? 0],
        ["Most Active Camera", m.most_active_camera || "—"],
        ["Top Species", m.top_species || "—"],
      ]
        .map(
          ([label, val]) => `
          <div class="ws-v2-kpi">
            <div class="ws-v2-kpi-label">${escapeHtml(label)}</div>
            <div class="ws-v2-kpi-value">${escapeHtml(val)}</div>
          </div>`
        )
        .join("");

      renderBarList("ws-chart-health-dist", v.health_distribution, "label", "count");
      renderBarList("ws-chart-species-dist", v.species_distribution, "species", "count");
      renderBarList("ws-chart-daily-wildlife", v.wildlife_detections_by_day, "date", "count");
      renderBarList("ws-chart-quality-trends", v.image_quality_trends, "date", "avg_score");
    } catch (err) {
      kpiContainer.innerHTML = `<p>Unable to load analytics: ${escapeHtml(err.message)}</p>`;
    }
  }

  // -------------------------------------------------------------------------
  // First-Interface Login Gate, Role Dashboards & Worker Photo Registry
  // -------------------------------------------------------------------------
  function applyRoleDashboard(user) {
    const gate = document.getElementById("ws-auth-gate");
    const statusEl = document.getElementById("ws-auth-status");
    const adminEls = document.querySelectorAll(".ws-admin-only");

    if (!user) {
      if (gate) {
        gate.hidden = false;
        gate.style.display = "flex";
      }
      adminEls.forEach((el) => {
        el.hidden = true;
        el.style.display = "none";
      });
      if (statusEl) statusEl.textContent = "Signed out";
      return;
    }

    if (gate) {
      gate.hidden = true;
      gate.style.setProperty("display", "none", "important");
    }
    const isAdmin = user.role === "admin";
    adminEls.forEach((el) => {
      el.hidden = !isAdmin;
      el.style.display = isAdmin ? "" : "none";
    });
    if (statusEl) {
      statusEl.textContent = `${isAdmin ? "Admin" : "Worker"}: ${user.username}`;
    }
    loadAlerts();
    loadAIHealth();
    loadLifecycleReminders();
    loadWildlifeMonitoring();
    loadAnalyticsDashboard();
    if (isAdmin) {
      loadWorkers();
      window.location.hash = "#ws-admin-workspace";
      document.getElementById("ws-admin-workspace")?.scrollIntoView({ behavior: "smooth" });
    } else {
      window.location.hash = "#overview";
      document.getElementById("overview")?.scrollIntoView({ behavior: "smooth" });
    }
  }

  async function loadAuthStatus() {
    try {
      const data = await apiJson("/api/auth/me");
      if (data.authenticated && data.user) {
        applyRoleDashboard(data.user);
      } else {
        applyRoleDashboard(null);
      }
    } catch (_) {
      applyRoleDashboard(null);
    }
  }

  async function loadWorkers() {
    const container = document.getElementById("ws-workers-list");
    if (!container) return;
    try {
      const workers = await apiJson("/api/workers");
      if (!workers.length) {
        container.innerHTML = '<p class="ws-v2-kpi-label">No authorized workers registered yet. Unregistered people in camera captures will be flagged as Potential Hunters.</p>';
        return;
      }
      container.innerHTML = workers
        .map(
          (w) => `
          <div class="ws-worker-card">
            <img class="ws-worker-avatar" src="${escapeHtml(w.photo_url)}" alt="${escapeHtml(w.name)}">
            <div style="flex:1;">
              <strong>${escapeHtml(w.name)}</strong>
              <div style="font-size:0.8rem;color:#a7f3d0;">${escapeHtml(w.role_title || "Forest Worker")} ${w.badge_id ? `· ${escapeHtml(w.badge_id)}` : ""}</div>
            </div>
            <button type="button" class="ws-v2-btn ws-v2-btn-secondary" data-del-worker="${w.id}">Remove</button>
          </div>`
        )
        .join("");

      container.querySelectorAll("[data-del-worker]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await apiJson(`/api/workers/${btn.getAttribute("data-del-worker")}`, { method: "DELETE" });
          loadWorkers();
        });
      });
    } catch (err) {
      container.innerHTML = `<p>${escapeHtml(err.message)}</p>`;
    }
  }

  function setupAdminControls() {
    // Role tabs in login gate
    document.querySelectorAll("[data-gate-role]").forEach((tab) => {
      tab.addEventListener("click", () => {
        document.querySelectorAll("[data-gate-role]").forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        const role = tab.getAttribute("data-gate-role");
        const userIn = document.getElementById("ws-gate-username");
        if (userIn && !userIn.value) {
          userIn.placeholder = "Enter username";
        }
      });
    });

    const gateForm = document.getElementById("ws-gate-login-form");
    const gateErr = document.getElementById("ws-gate-error");
    if (gateForm) {
      gateForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (gateErr) gateErr.textContent = "";
        const username = document.getElementById("ws-gate-username").value.trim();
        const password = document.getElementById("ws-gate-password").value;
        try {
          const res = await apiJson("/api/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username, password }),
          });
          applyRoleDashboard(res.user);
        } catch (err) {
          if (gateErr) gateErr.textContent = err.message;
        }
      });
    }

    const logoutBtn = document.getElementById("ws-logout-btn");
    if (logoutBtn) {
      logoutBtn.addEventListener("click", async () => {
        await apiJson("/api/auth/logout", { method: "POST" }).catch(() => {});
        applyRoleDashboard(null);
      });
    }

    const workerForm = document.getElementById("ws-worker-form");
    const workerMsg = document.getElementById("ws-worker-msg");
    if (workerForm) {
      workerForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const photoFile = document.getElementById("ws-worker-photo")?.files?.[0];
        if (!photoFile) return;
        const fd = new FormData();
        fd.append("name", document.getElementById("ws-worker-name").value.trim());
        fd.append("badge_id", document.getElementById("ws-worker-badge").value.trim());
        fd.append("role_title", document.getElementById("ws-worker-role-title").value.trim());
        fd.append("photo", photoFile, photoFile.name);
        const wUser = (document.getElementById("ws-worker-username")?.value || "").trim();
        const wPass = document.getElementById("ws-worker-password")?.value || "";
        if (wUser) {
          fd.append("username", wUser);
          fd.append("password", wPass);
        }
        try {
          await apiJson("/api/workers", { method: "POST", body: fd });
          if (workerMsg) workerMsg.textContent = "Worker registered successfully.";
          workerForm.reset();
          loadWorkers();
        } catch (err) {
          if (workerMsg) workerMsg.textContent = err.message;
        }
      });
    }


    const createUserForm = document.getElementById("ws-create-user-form");
    const createUserMsg = document.getElementById("ws-create-user-msg");
    if (createUserForm) {
      createUserForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const res = await apiJson("/api/auth/register", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              username: document.getElementById("ws-new-user-name").value.trim(),
              password: document.getElementById("ws-new-user-pass").value,
              role: document.getElementById("ws-new-user-role").value,
            }),
          });
          if (createUserMsg) createUserMsg.textContent = `Account '${res.username}' (${res.role}) created.`;
          createUserForm.reset();
        } catch (err) {
          if (createUserMsg) createUserMsg.textContent = err.message;
        }
      });
    }

    const backupBtn = document.getElementById("ws-create-backup-btn");
    const backupMsg = document.getElementById("ws-admin-msg");
    if (backupBtn) {
      backupBtn.addEventListener("click", async () => {
        try {
          const res = await apiJson("/api/admin/backup", { method: "POST" });
          if (backupMsg) backupMsg.textContent = `Backup created: ${res.filename}`;
        } catch (err) {
          if (backupMsg) backupMsg.textContent = err.message;
        }
      });
    }
  }


  // -------------------------------------------------------------------------
  // Image Analysis: Always show clear Person / Hunter / Worker / Wildlife summary
  // -------------------------------------------------------------------------
  function renderAnalysisDetectionSummary(detections) {
    const box = document.getElementById("ws-analysis-detection-summary");
    if (!box) return;
    const list = Array.isArray(detections) ? detections : [];
    if (!list.length) {
      box.style.display = "block";
      box.innerHTML = '<p class="ws-v2-kpi-label" style="margin:0;">Detection Summary: No people or wildlife detected in this frame.</p>';
      return;
    }
    box.style.display = "block";
    const rows = list
      .map((d) => {
        const label = d.label || d.species || d.category || "Object";
        const conf = d.confidence != null ? `${(Number(d.confidence) * 100).toFixed(1)}%` : "";
        const isHunter = d.person_status === "potential_hunter" || /potential hunter/i.test(label);
        const isWorker = d.person_status === "authorized_worker" || /authorized worker/i.test(label);
        const badge = isHunter
          ? "ws-badge-crit"
          : isWorker
          ? "ws-badge-ok"
          : "ws-badge-neutral";
        const note = isHunter
          ? ' <span style="color:#fecaca;font-size:0.8rem;">— Unregistered person: flagged as Warning &amp; sent to Admin Alerts</span>'
          : isWorker
          ? ' <span style="color:#bbf7d0;font-size:0.8rem;">— Verified Registered Worker</span>'
          : "";
        return `<div style="display:flex;align-items:center;flex-wrap:wrap;gap:0.5rem;margin-top:0.35rem;">
          <span class="ws-v2-badge ${badge}">${escapeHtml(label)}</span>
          ${conf ? `<span style="font-size:0.82rem;color:#cbd5e1;">${escapeHtml(conf)}</span>` : ""}
          ${note}
        </div>`;
      })
      .join("");
    box.innerHTML = `<h4 style="margin:0 0 0.35rem;">Person &amp; Wildlife Identification</h4>${rows}`;
  }

  function getSelectedConnectedDeviceInfo() {
    const sel = document.getElementById("connected-device-select");
    if (!sel || !sel.value) return { device_uid: "", device_label: "" };
    const opt = sel.options[sel.selectedIndex];
    return {
      device_uid: String(sel.value || "").trim(),
      device_label: String(opt ? opt.textContent : "").trim(),
    };
  }

  function setupConnectedDeviceGuard() {
    const sel = document.getElementById("connected-device-select");
    const detectBtn = document.getElementById("detect-connected-cameras");
    const startBtn = document.getElementById("start-connected-camera");
    const regBtn = document.getElementById("register-connected-camera");
    const actionsEl = document.querySelector("#connected-camera-devices .form-actions");
    if (!sel || !actionsEl) return;

    let msgEl = document.getElementById("ws-connected-device-guard-msg");
    if (!msgEl) {
      msgEl = document.createElement("p");
      msgEl.id = "ws-connected-device-guard-msg";
      msgEl.style.cssText = "margin:0.65rem 0 0;font-size:0.86rem;";
      actionsEl.insertAdjacentElement("afterend", msgEl);
    }

    const checkBatteryAndDuplicate = async () => {
      const notes = [];
      if (typeof navigator.getBattery === "function") {
        try {
          const bat = await navigator.getBattery();
          const pct = Math.round((bat.level || 0) * 100);
          const estVolt = (3.0 + (bat.level || 0) * 1.2).toFixed(2);
          const pctEl = document.getElementById("camera-battery-percent");
          const voltEl = document.getElementById("camera-battery-voltage");
          if (pctEl && !pctEl.value) pctEl.value = String(pct);
          if (voltEl && !voltEl.value) voltEl.value = estVolt;
          notes.push(`Battery: ${pct}% (${bat.charging ? "Charging" : "On Battery"}, ~${estVolt}V)`);
        } catch (_) {}
      }

      const info = getSelectedConnectedDeviceInfo();
      let dupCam = null;
      if (info.device_uid || info.device_label) {
        try {
          const cams = await apiJson(`/api/cameras?_=${Date.now()}`);
          dupCam = (cams || []).find(
            (c) =>
              (info.device_uid && c.device_uid && c.device_uid === info.device_uid) ||
              (info.device_label && c.device_label && c.device_label === info.device_label)
          );
        } catch (_) {}
      }

      if (dupCam) {
        msgEl.style.color = "#fbbf24";
        msgEl.textContent = `Camera "${info.device_label || info.device_uid}" is already registered as ${dupCam.id}. Use ${dupCam.id} with "Start Selected Camera" → "Capture and Analyze" (cannot register the same camera with a different ID).${notes.length ? " · " + notes.join(" · ") : ""}`;
      } else {
        msgEl.style.color = "#86efac";
        msgEl.textContent = notes.join(" · ");
      }
      return dupCam;
    };

    sel.addEventListener("change", checkBatteryAndDuplicate);
    if (detectBtn) detectBtn.addEventListener("click", () => setTimeout(checkBatteryAndDuplicate, 700));
    if (startBtn) startBtn.addEventListener("click", () => setTimeout(checkBatteryAndDuplicate, 500));

    if (regBtn) {
      regBtn.addEventListener(
        "click",
        async (ev) => {
          if (regBtn.dataset.wsBypass === "1") {
            regBtn.dataset.wsBypass = "";
            return;
          }
          ev.preventDefault();
          ev.stopImmediatePropagation();
          const dup = await checkBatteryAndDuplicate();
          if (dup) {
            const idInput = document.getElementById("connected-camera-id");
            if (idInput) idInput.value = dup.id;
            return;
          }
          regBtn.dataset.wsBypass = "1";
          regBtn.click();
        },
        true
      );
    }
  }

  function setupAnalysisDetectionInterceptor() {
    if (window.__wsFetchWrapped) return;
    window.__wsFetchWrapped = true;
    const origFetch = window.fetch.bind(window);
    window.fetch = async function (...args) {
      try {
        const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
        const init = args[1] || {};
        const method = String(init.method || "GET").toUpperCase();
        if (method === "POST" && /\/api\/cameras(?:\?|$)/.test(url) && typeof init.body === "string") {
          const bodyObj = JSON.parse(init.body);
          const info = getSelectedConnectedDeviceInfo();
          if (info.device_uid && !bodyObj.device_uid) bodyObj.device_uid = info.device_uid;
          if (info.device_label && !bodyObj.device_label) bodyObj.device_label = info.device_label;
          if ((bodyObj.battery_percent == null || bodyObj.battery_percent === "") && typeof navigator.getBattery === "function") {
            try {
              const bat = await navigator.getBattery();
              bodyObj.battery_percent = Math.round((bat.level || 0) * 100);
              if (bodyObj.battery_voltage == null || bodyObj.battery_voltage === "") {
                bodyObj.battery_voltage = Number((3.0 + (bat.level || 0) * 1.2).toFixed(2));
              }
            } catch (_) {}
          }
          args[1] = { ...init, body: JSON.stringify(bodyObj) };
        }
      } catch (_) {}
      const res = await origFetch(...args);
      try {
        const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
        if (url.includes("/api/detect") || url.includes("/api/analyze")) {
          const clone = res.clone();
          clone.json().then((data) => {
            const dets =
              (data && data.detections) ||
              (data && data.wildlife_detection && data.wildlife_detection.detections) ||
              null;
            if (dets !== null) {
              renderAnalysisDetectionSummary(dets);
            }
            if (url.includes("/api/analyze")) {
              loadAlerts();
              loadAIHealth();
            }
          }).catch(() => {});
        }
      } catch (_) {}
      return res;
    };
  }

  document.addEventListener("DOMContentLoaded", () => {
    const safeRun = (fn) => {
      try {
        fn();
      } catch (err) {
        console.error("[WildSense]", err);
      }
    };
    safeRun(setupLifecycleFormSync);
    safeRun(setupHardwareAutoDetect);
    safeRun(setupWildlifeIdentifier);
    safeRun(setupGoToWildlifeButton);
    safeRun(setupRegisteredCameraActions);
    safeRun(setupAutoRefresh);
    safeRun(setupWarrantyAutoCalc);
    safeRun(setupMaintenanceForm);
    safeRun(setupAdminControls);
    safeRun(setupConnectedDeviceGuard);
    safeRun(setupAnalysisDetectionInterceptor);

    const refreshBtn = document.getElementById("ws-manual-refresh-btn");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", () => {
        loadAlerts();
        loadAIHealth();
        loadLifecycleReminders();
        loadWildlifeMonitoring();
        loadAnalyticsDashboard();
      });
    }

    const wildlifeFilterBtn = document.getElementById("ws-wildlife-filter-btn");
    if (wildlifeFilterBtn) {
      wildlifeFilterBtn.addEventListener("click", loadWildlifeMonitoring);
    }


    const imgUpload = document.getElementById("image-upload");
    if (imgUpload) {
      imgUpload.addEventListener("change", () => {
        setTimeout(() => {
          loadAlerts();
          loadAIHealth();
        }, 2500);
      });
    }

    loadAuthStatus();
    loadAlerts();
    loadAIHealth();
    loadLifecycleReminders();
    loadWildlifeMonitoring();
    loadAnalyticsDashboard();
  });
})();
