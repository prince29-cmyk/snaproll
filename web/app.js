/* SnapRoll website - all pages run here, in the browser.
   Data comes from server.py through small JSON requests (/api/...).
   Safety: text is always added with textContent (never as HTML), so a name typed
   into a form can never run as code on the page. */
"use strict";

(() => {
  const root = document.getElementById("app");
  const state = { me: null, classes: null, pick: {}, cleanups: [] };

  // ================================================================ helpers
  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") el.className = value;
      else if (key === "text") el.textContent = value;
      else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
      else if (["value", "checked", "disabled", "selected", "hidden", "multiple"].includes(key)) el[key] = value;
      else el.setAttribute(key, value === true ? "" : value);
    }
    add(el, kids);
    return el;
  }
  function add(el, kids) {
    for (const kid of kids.flat(Infinity)) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }
  const SVG = "http://www.w3.org/2000/svg";
  function s(tag, attrs, ...kids) {
    const el = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, v);
    for (const kid of kids.flat()) if (kid) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return el;
  }
  const clear = (el) => { el.replaceChildren(); return el; };
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function fmtDate(iso, withYear = true) {
    if (!iso) return "—";
    const [y, m, d] = iso.slice(0, 10).split("-");
    return `${Number(d)} ${MONTHS[Number(m) - 1]}${withYear ? " " + y : ""}`;
  }
  const today = () => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  };
  const pctText = (v) => (v === null || v === undefined ? "—" : `${Number(v).toFixed(1)}%`);
  const LOW = () => (state.me && state.me.low) || 75;

  // ================================================================ server
  class Quiet extends Error {}
  async function call(method, path, body, isForm) {
    const options = { method, headers: { "X-SnapRoll": "1" }, credentials: "same-origin" };
    if (method === "GET" && body) {
      const query = new URLSearchParams();
      for (const [k, v] of Object.entries(body)) if (v !== undefined && v !== null) query.set(k, v);
      path += "?" + query;
    } else if (isForm) options.body = body;
    else if (body) { options.body = JSON.stringify(body); options.headers["Content-Type"] = "application/json"; }
    let response;
    try { response = await fetch(path, options); }
    catch { throw new Error("Cannot reach SnapRoll. Is the server still running?"); }
    let data = {};
    try { data = await response.json(); } catch { /* not JSON */ }
    if (response.status === 401 && data.signed_out) {
      toast(data.error, "error");
      await moveTo("#/");
      throw new Quiet();
    }
    if (!response.ok) throw new Error(data.error || "Something went wrong. Please try again.");
    return data;
  }
  const api = {
    get: (path, query) => call("GET", path, query),
    post: (path, body) => call("POST", path, body || {}),
    form: (path, form) => call("POST", path, form, true),
  };
  function report(error) { if (!(error instanceof Quiet)) toast(error.message, "error"); }
  function done(result) {
    if (result && result.message) toast(result.message);
    for (const note of (result && result.notes) || []) toast(note, "info", 9000);
  }

  // ================================================================ feedback
  function toast(message, kind = "good", ms = 5000) {
    const el = h("div", { class: `toast ${kind}`, text: message });
    document.getElementById("toasts").append(el);
    setTimeout(() => el.remove(), ms);
  }
  function busy(message) {
    const el = h("div", { class: "overlay" }, h("div", { class: "box" }, h("div", { class: "spinner" }), h("p", { text: message })));
    document.body.append(el);
    return () => el.remove();
  }
  async function withButton(button, work) {
    const label = button.textContent;
    button.disabled = true; button.textContent = "Please wait…";
    try { return await work(); } catch (error) { report(error); } finally { button.disabled = false; button.textContent = label; }
  }
  // 🌙 / ☀️ button: switches dark mode and remembers it in this browser.
  function themeButton(extra = "") {
    const dark = () => document.documentElement.getAttribute("data-theme") === "dark";
    const label = () => (dark() ? "☀️" : "🌙");
    const title = () => (dark() ? "Switch to light mode" : "Switch to dark mode");
    const btn = h("button", { class: `btn small theme-btn ${extra}`, type: "button", text: label(), title: title(), "aria-label": title() });
    btn.addEventListener("click", () => {
      const next = dark() ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("snaproll-theme", next); } catch { /* private mode */ }
      document.querySelectorAll(".theme-btn").forEach((b) => { b.textContent = label(); b.title = title(); b.setAttribute("aria-label", title()); });
    });
    return btn;
  }
  const note = (kind, ...text) => h("div", { class: `note ${kind}` }, h("p", {}, ...text));
  const skeleton = () => h("div", { class: "skeleton" });

  // ================================================================ pieces
  function field(label, input, hint) {
    return h("label", { class: "field" }, h("span", {}, label, hint ? h("small", { text: ` · ${hint}` }) : null), input);
  }
  function select(options, value, onchange) {
    const el = h("select", { onchange: () => onchange && onchange(el.value) },
      options.map((o) => {
        const [v, label] = Array.isArray(o) ? o : [o, o];
        return h("option", { value: v, text: label, selected: v === value });
      }));
    return el;
  }
  function checkbox(label, checked, onchange) {
    const box = h("input", { type: "checkbox", checked, onchange: () => onchange && onchange(box.checked) });
    return { el: h("label", { class: "check" }, box, h("span", { text: label })), box };
  }
  function cards(items) {
    return h("div", { class: "cards" }, items.map(([label, value, tone]) =>
      h("div", { class: `card ${tone || ""}` }, h("div", { class: "label", text: label }), h("div", { class: "value", text: value }))));
  }
  function pctBar(value) {
    if (value === null || value === undefined) return h("span", { class: "muted", text: "No classes yet" });
    const fill = h("div", { class: "fill" });
    fill.style.width = `${Math.max(0, Math.min(100, value))}%`;
    return h("div", { class: `bar ${value < LOW() ? "low" : ""}` }, h("div", { class: "track" }, fill), h("b", { text: pctText(value) }));
  }
  function statusPill(status) {
    const map = { Present: ["good", "✅ Present"], Absent: ["bad", "❌ Absent"], OD: ["od", "🏅 OD"] };
    const [cls, label] = map[status] || ["", status];
    return h("span", { class: `pill ${cls}`, text: label });
  }
  function panel(title, ...kids) { return h("section", { class: "panel" }, title ? h("h2", { text: title }) : null, ...kids); }

  /* A table with optional search, tick boxes and "show more". */
  function table({ columns, rows, select: pick, search, empty = "Nothing here yet.", limit = 200, onselect }) {
    const chosen = new Set((pick && pick.initial) || []);
    const boxes = new Map();
    let query = "", shown = limit;
    const body = h("tbody");
    const more = h("button", { class: "btn small", text: "Show more", onclick: () => { shown += limit; draw(); } });
    const allBox = pick ? h("input", { type: "checkbox", "aria-label": "Tick all", onchange: () => {
      for (const row of filtered()) if (!(pick.disabled && pick.disabled(row))) allBox.checked ? chosen.add(row[pick.key]) : chosen.delete(row[pick.key]);
      draw(); onselect && onselect(chosen);
    } }) : null;
    const head = h("thead", {}, h("tr", {},
      pick ? h("th", {}, h("label", { class: "check" }, allBox, h("span", { text: pick.label || "" }))) : null,
      columns.map((c) => h("th", { class: c.num ? "num" : "", text: c.label }))));
    function filtered() {
      if (!query) return rows;
      const q = query.toLowerCase();
      return rows.filter((r) => columns.some((c) => String(r[c.key] ?? "").toLowerCase().includes(q)));
    }
    function draw() {
      clear(body); boxes.clear();
      const list = filtered();
      if (!list.length) body.append(h("tr", { class: "empty-row" }, h("td", { colspan: columns.length + (pick ? 1 : 0), text: query ? "No match." : empty })));
      for (const row of list.slice(0, shown)) {
        const tr = h("tr");
        if (pick) {
          const key = row[pick.key];
          const box = h("input", { type: "checkbox", checked: chosen.has(key), disabled: pick.disabled && pick.disabled(row),
            "aria-label": `Tick ${key}`, onchange: () => { box.checked ? chosen.add(key) : chosen.delete(key); onselect && onselect(chosen); } });
          boxes.set(key, box);
          tr.append(h("td", {}, box));
        }
        for (const c of columns) {
          const value = c.render ? c.render(row) : (row[c.key] === null || row[c.key] === undefined || row[c.key] === "" ? "—" : row[c.key]);
          tr.append(h("td", { class: c.num ? "num" : "" }, value));
        }
        body.append(tr);
      }
      more.hidden = list.length <= shown;
      if (allBox) allBox.checked = list.length > 0 && list.every((r) => chosen.has(r[pick.key]) || (pick.disabled && pick.disabled(r)));
    }
    const searchBox = search ? h("input", { type: "search", placeholder: typeof search === "string" ? search : "🔍 Search…",
      oninput: () => { query = searchBox.value.trim(); shown = limit; draw(); } }) : null;
    draw();
    return {
      el: h("div", {}, searchBox ? h("div", { class: "table-tools" }, searchBox) : null,
        h("div", { class: "table-wrap" }, h("table", {}, head, body)), h("div", { class: "btn-row" }, more)),
      chosen,
      tick(key, on) { on ? chosen.add(key) : chosen.delete(key); if (boxes.has(key)) boxes.get(key).checked = on; onselect && onselect(chosen); },
    };
  }

  function downloadCSV(name, columns, rows) {
    const cell = (v) => { const t = v === null || v === undefined ? "" : String(v); return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t; };
    const lines = [columns.map((c) => cell(c.label)).join(",")]
      .concat(rows.map((r) => columns.map((c) => cell(c.csv ? c.csv(r) : r[c.key])).join(",")));
    // ﻿ makes Excel show non-English names correctly.
    const blob = new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
    const link = h("a", { href: URL.createObjectURL(blob), download: name });
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 2000);
  }
  const csvButton = (label, name, columns, rows) => h("button", { class: "btn small", text: `⬇️ ${label}`, onclick: () => downloadCSV(name, columns, rows) });

  /* Bar chart of percentages with the minimum-attendance line. */
  const tip = h("div", { class: "chart-tip" });
  document.body.append(tip);
  function barChart(data, { horizontal = false } = {}) {
    const limit = LOW();
    const showTip = (event, text) => { tip.textContent = text; tip.style.display = "block"; tip.style.left = `${event.clientX + 12}px`; tip.style.top = `${event.clientY - 30}px`; };
    const hideTip = () => { tip.style.display = "none"; };
    let svg;
    if (!horizontal) {
      const W = 760, H = 300, L = 52, R = 12, T = 14, B = 40;
      const step = (W - L - R) / Math.max(1, data.length);
      const bw = Math.min(34, step * 0.6);
      const y = (v) => T + (H - T - B) * (1 - v / 100);
      svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "Attendance percentage chart" });
      for (const v of [0, 25, 50, 75, 100]) {
        svg.append(s("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "gridline" }));
        svg.append(s("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end", class: "axis-text" }, `${v}%`));
      }
      data.forEach((d, i) => {
        const x = L + i * step + (step - bw) / 2;
        const top = y(d.value);
        const bar = s("rect", { x, y: top, width: bw, height: Math.max(0, y(0) - top), rx: 4, class: `bar-mark ${d.value < limit ? "low" : ""}` });
        bar.addEventListener("mousemove", (e) => showTip(e, `${d.label}: ${d.value.toFixed(1)}%`));
        bar.addEventListener("mouseleave", hideTip);
        svg.append(bar);
        if (data.length <= 8 || i % 2 === 0 || i === data.length - 1) svg.append(s("text", { x: x + bw / 2, y: H - 12, "text-anchor": "middle", class: "axis-text" }, d.short || d.label));
      });
      svg.append(s("line", { x1: L, x2: W - R, y1: y(limit), y2: y(limit), class: "limit" }));
    } else {
      const W = 760, rowH = 40, L = 190, R = 64, T = 10;
      const H = T * 2 + rowH * data.length + 24;
      const x = (v) => L + (W - L - R) * (v / 100);
      svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "Attendance by subject chart" });
      for (const v of [0, 25, 50, 75, 100]) {
        svg.append(s("line", { x1: x(v), x2: x(v), y1: T, y2: H - 18, class: "gridline" }));
        svg.append(s("text", { x: x(v), y: H - 4, "text-anchor": "middle", class: "axis-text" }, `${v}%`));
      }
      data.forEach((d, i) => {
        const yy = T + i * rowH + 7;
        svg.append(s("text", { x: L - 10, y: yy + 16, "text-anchor": "end", class: "axis-text" }, d.label.length > 22 ? d.label.slice(0, 21) + "…" : d.label));
        const bar = s("rect", { x: L, y: yy, width: Math.max(0, x(d.value) - L), height: 22, rx: 4, class: `bar-mark ${d.value < limit ? "low" : ""}` });
        bar.addEventListener("mousemove", (e) => showTip(e, `${d.label}: ${d.value.toFixed(1)}%`));
        bar.addEventListener("mouseleave", hideTip);
        svg.append(bar);
        svg.append(s("text", { x: x(d.value) + 6, y: yy + 16, class: "axis-text" }, `${d.value.toFixed(0)}%`));
      });
      svg.append(s("line", { x1: x(limit), x2: x(limit), y1: T, y2: H - 18, class: "limit" }));
    }
    return h("div", {}, svg, h("div", { class: "legend" },
      h("span", {}, h("i", { class: "lg-coral" }), `At or above ${limit}%`),
      h("span", {}, h("i", { class: "lg-rust" }), `Below ${limit}%`),
      h("span", { text: `Dashed line = ${limit}% minimum` })));
  }

  /* Pick photos from files (drag & drop too) or the webcam. Photos stay in the browser until sent. */
  function photoPicker({ max = 3, label = "Photos", hint = "" } = {}) {
    let items = [];
    let stream = null;
    const thumbs = h("div", { class: "thumbs" });
    const counter = h("small", { class: "muted" });
    const input = h("input", { type: "file", accept: "image/jpeg,image/png", multiple: max > 1, hidden: true,
      onchange: () => { addFiles([...input.files]); input.value = ""; } });
    const video = h("video", { autoplay: true, playsinline: true, muted: true });
    const camera = h("div", { class: "camera", hidden: true }, video,
      h("div", { class: "btn-row" },
        h("button", { class: "btn primary", type: "button", text: "📸 Take photo", onclick: snap }),
        h("button", { class: "btn", type: "button", text: "Close camera", onclick: stopCamera })));
    function addFiles(files) {
      for (const file of files) {
        if (!/^image\/(jpeg|png)$/.test(file.type)) { toast(`${file.name} is not a JPG or PNG photo.`, "error"); continue; }
        if (items.length >= max) { toast(`Only ${max} photo(s) can be used.`, "info"); break; }
        items.push({ file, url: URL.createObjectURL(file) });
      }
      draw();
    }
    function draw() {
      clear(thumbs);
      items.forEach((item, i) => thumbs.append(h("div", { class: "thumb" },
        h("img", { src: item.url, alt: item.file.name }),
        h("button", { type: "button", "aria-label": "Remove photo", text: "×", onclick: () => { URL.revokeObjectURL(item.url); items.splice(i, 1); draw(); } }),
        h("span", { text: item.file.name }))));
      counter.textContent = `${items.length} of ${max} photo(s)`;
    }
    async function startCamera() {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1920 }, height: { ideal: 1080 } } });
        video.srcObject = stream; camera.hidden = false;
      } catch { toast("Could not open the webcam. Allow camera access in the browser.", "error"); }
    }
    function snap() {
      const canvas = h("canvas", { width: video.videoWidth, height: video.videoHeight });
      canvas.getContext("2d").drawImage(video, 0, 0);
      canvas.toBlob((blob) => blob && addFiles([new File([blob], `webcam_${items.length + 1}.jpg`, { type: "image/jpeg" })]), "image/jpeg", 0.92);
    }
    function stopCamera() { if (stream) stream.getTracks().forEach((t) => t.stop()); stream = null; camera.hidden = true; }
    state.cleanups.push(stopCamera);
    const drop = h("div", { class: "drop",
      ondragover: (e) => { e.preventDefault(); drop.classList.add("over"); },
      ondragleave: () => drop.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); drop.classList.remove("over"); addFiles([...e.dataTransfer.files]); } },
      h("div", { class: "big-ico", text: "🖼️" }),
      h("p", {}, h("b", { text: label }), hint ? h("br") : null, hint ? h("small", { class: "muted", text: hint }) : null),
      h("div", { class: "btn-row", style: null },
        h("button", { class: "btn soft", type: "button", text: "📁 Choose photos", onclick: () => input.click() }),
        navigator.mediaDevices ? h("button", { class: "btn", type: "button", text: "📷 Use webcam", onclick: startCamera }) : null,
        counter),
      input, camera, thumbs);
    draw();
    return { el: drop, files: () => items.map((i) => i.file), clear: () => { items.forEach((i) => URL.revokeObjectURL(i.url)); items = []; draw(); } };
  }

  /* Section + subject menus with only this teacher's classes. */
  async function classes(refresh) {
    if (!state.classes || refresh) state.classes = await api.get("/api/t/classes");
    return state.classes;
  }
  function classPicker(c, { allSubjects = false, initial = {}, onchange } = {}) {
    let section = initial.section && c.sections.includes(initial.section) ? initial.section : (state.pick.section && c.sections.includes(state.pick.section) ? state.pick.section : c.sections[0]);
    const subjectsOf = (sec) => (allSubjects ? [["", "All my subjects"]] : []).concat(c.subjects[sec] || []);
    let subject = initial.subject !== undefined && subjectsOf(section).some((o) => (Array.isArray(o) ? o[0] : o) === initial.subject) ? initial.subject
      : (allSubjects ? "" : (state.pick.subject && (c.subjects[section] || []).includes(state.pick.subject) ? state.pick.subject : (c.subjects[section] || [])[0]));
    const subjectBox = h("div");
    const drawSubjects = () => { clear(subjectBox).append(field("Subject", select(subjectsOf(section), subject, (v) => { subject = v; remember(); changed(); }))); };
    const remember = () => { state.pick.section = section; if (subject) state.pick.subject = subject; };
    const changed = () => onchange && onchange({ section, subject });
    const sectionField = field("Section", select(c.sections, section, (v) => {
      section = v; const opts = subjectsOf(section).map((o) => (Array.isArray(o) ? o[0] : o));
      if (!opts.includes(subject)) subject = opts[0]; drawSubjects(); remember(); changed();
    }));
    drawSubjects(); remember();
    return { fields: [sectionField, subjectBox], value: () => ({ section, subject }) };
  }

  // ================================================================ router
  const TEACHER_PAGES = {
    home: ["🏠", "Home", "Today at a glance", pageHome],
    take: ["📸", "Take Attendance", "Choose a class, add class photos, then check the list", pageTake],
    register: ["🧑‍🎓", "Register Student", "Teach SnapRoll a new face", pageRegister],
    dashboard: ["📊", "Dashboard", "See how attendance is going and who needs help", pageDashboard],
    report: ["📄", "Student Report", "Everything about one student's attendance", pageReport],
    edit: ["✏️", "Edit Attendance", "Correct a class that was already saved", pageEdit],
    od: ["🏅", "On Duty (OD)", "Give attendance to students away for sports or events", pageOD],
    timetable: ["🗓️", "Timetable", "Weekly classes. Students see their upcoming classes from this", pageTimetable],
    manage: ["🗂️", "Manage Students", "Sections, subjects, extra photos, learned looks and removing", pageManage],
    history: ["📜", "Edit History", "Who took, changed or deleted attendance, and when", pageHistory],
    accuracy: ["🎯", "Accuracy Test", "Measure SnapRoll on a real class photo. Nothing is saved as attendance", pageAccuracy],
    backup: ["💾", "Backup & Restore", "Keep a safe copy of all the data", pageBackup],
    account: ["🔑", "My Account", "Your details, your classes and your PIN", pageTeacherAccount],
  };
  const STUDENT_PAGES = {
    mine: ["📈", "My Attendance", "How you are doing in every subject", pageMine],
    skip: ["🤔", "Can I skip?", "Plan your leave and stay above the minimum", pageSkip],
    odreq: ["📝", "Request OD", "Ask your class advisor for On Duty with a letter and proofs", pageOdRequest],
    upcoming: ["🗓️", "Upcoming Classes", "Your classes for the next 7 days", pageUpcoming],
    saccount: ["🔑", "My Account", "Your details and your password", pageStudentAccount],
  };
  const routeName = () => location.hash.replace(/^#\/?/, "").split("?")[0];
  const go = (name) => { if (routeName() === name) render(); else location.hash = `#/${name}`; };

  /* After signing in or out: change the address WITHOUT drawing the old page, then reload who is signed in. */
  async function moveTo(hash) { history.replaceState(null, "", hash); state.me = null; await boot(); }

  async function boot() {
    try { state.me = await api.get("/api/me"); }
    catch (error) { clear(root).append(h("div", { class: "boot" }, h("p", { text: error.message }))); return; }
    state.classes = null;
    render();
  }

  function render() {
    state.cleanups.splice(0).forEach((f) => f());
    tip.style.display = "none";
    const me = state.me;
    if (!me) return;
    if (routeName().startsWith("checkin/")) return renderCheckin(routeName().slice(8));
    if (!me.role) return renderPublic(routeName());
    if (me.role === "pin") return renderPin();
    renderShell(routeName());
  }
  window.addEventListener("hashchange", render);

  // ================================================================ website
  function siteHeader() {
    const scrollTo = (id) => () => { if (routeName()) { location.hash = "#/"; setTimeout(() => document.getElementById(id)?.scrollIntoView(), 50); } else document.getElementById(id)?.scrollIntoView(); };
    return h("header", { class: "site-header" }, h("div", { class: "inner" },
      h("a", { class: "logo", href: "#/" }, h("img", { src: "/favicon.ico", alt: "" }), "SnapRoll"),
      h("nav", { class: "site-nav", "aria-label": "Main" },
        h("a", { href: "#/", text: "Features", onclick: (e) => { e.preventDefault(); scrollTo("features")(); } }),
        h("a", { href: "#/", text: "How it works", onclick: (e) => { e.preventDefault(); scrollTo("how")(); } }),
        h("a", { href: "#/", text: "Privacy", onclick: (e) => { e.preventDefault(); scrollTo("privacy")(); } }),
        h("a", { href: "#/", text: "Demo", onclick: (e) => { e.preventDefault(); scrollTo("demo")(); } })),
      h("div", { class: "actions" },
        themeButton("ghost"),
        h("a", { class: "btn ghost", href: "#/sign-up", text: "Create account" }),
        h("a", { class: "btn primary", href: "#/sign-in", text: "Sign in" }))));
  }

  function renderPublic(name) {
    clear(root);
    document.title = "SnapRoll · Smart Attendance";
    root.append(siteHeader());
    if (name === "sign-in") return root.append(viewSignIn());
    if (name === "sign-up") return root.append(viewSignUp());
    root.append(viewLanding());
    window.scrollTo(0, 0);
  }

  // ================================================================ QR check-in (student's phone)
  function renderCheckin(code) {
    clear(root);
    document.title = "Check in · SnapRoll";
    const info = h("div", {}, skeleton());
    const roll = h("input", { type: "text", autocomplete: "username", placeholder: "e.g. CSE2301" });
    const password = h("input", { type: "password", autocomplete: "current-password" });
    const result = h("div");
    const send = h("button", { class: "btn primary big", type: "submit", text: "✅ Check in" });
    const form = h("form", { onsubmit: (e) => { e.preventDefault(); withButton(send, async () => {
      const r = await api.post("/api/checkin", { code, roll: roll.value, password: password.value });
      clear(result).append(note("good", r.message)); form.hidden = true;
    }); } }, field("Roll number", roll), field("Password", password), send);
    root.append(h("main", { class: "auth-wrap" }, h("div", { class: "auth-card" },
      h("a", { class: "logo", href: "#/" }, h("img", { src: "/favicon.ico", alt: "" }), "SnapRoll"),
      h("h1", { text: "📱 QR check-in" }), info, form, result,
      h("p", { class: "muted", text: "Use your own phone and your SnapRoll student account. No account yet? Create one on the teacher's laptop first. Your teacher sees who checked in and confirms it." }))));
    api.get("/api/checkin/info", { code }).then((c) => {
      clear(info).append(note("info", `${c.subject} · ${c.section} · ${fmtDate(c.date)}`));
    }).catch((error) => { clear(info).append(note("bad", error.message)); form.hidden = true; });
  }

  function person(size, label, unknown) {
    const head = h("div", { class: "head" }); head.style.width = head.style.height = `${size}px`;
    const body = h("div", { class: "body" }); body.style.width = `${size * 1.7}px`; body.style.height = `${size * 0.9}px`;
    const box = h("div", { class: "box" });
    box.style.width = box.style.height = `${size + 10}px`; box.style.top = "-5px";
    const tag = h("div", { class: "tag", text: label }); tag.style.top = `-${Math.max(16, size * 0.42)}px`;
    return h("div", { class: `person ${unknown ? "unknown" : ""}` }, box, tag, head, body);
  }

  function viewLanding() {
    const row = (top, people) => { const r = h("div", { class: "row" }, people); r.style.top = top; return r; };
    const demoButtons = () => h("div", { class: "btn-row" }, h("button", { class: "btn accent big", text: "👩‍🏫 Demo as a teacher", onclick: (e) => startDemo(e.target, "teacher") }),
      h("button", { class: "btn soft big", text: "🎓 Demo as a student", onclick: (e) => startDemo(e.target, "student") }));
    const features = [
      ["📸", "Whole class in one go", "Up to 3 photos per class: left, right and back rows. Every student is counted once."],
      ["🛡️", "Stops proxies", "Warns when a face looks like a printed photo or a phone screen."],
      ["🧠", "Learns new looks", "New beard, haircut or glasses? Confirm once and SnapRoll remembers."],
      ["⏰", "Knows your timetable", "Open Take Attendance in class and the section and subject are already filled in."],
      ["📊", "Dashboard & alerts", "See who is below 75% and email them an alert in one click."],
      ["🎓", "Students stay informed", "Students see their % and plan their leave with “Can I skip?”."],
    ];
    const steps = [
      ["Register students", "Add each student with up to 3 photos. Only numbers describing the face are saved."],
      ["Snap the class", "Take 1-3 photos of the classroom, or use the webcam."],
      ["Check the list", "Green = found. Fix any mistake with one tick, then save."],
      ["Watch the numbers", "Dashboards, reports, OD and alerts update instantly."],
    ];
    return h("main", {},
      h("section", { class: "hero" }, h("div", { class: "inner" },
        h("div", {},
          h("span", { class: "eyebrow", text: "🎓 Smart attendance with face recognition" }),
          h("h1", {}, "Attendance for the whole class, ", h("em", { text: "from one photo." })),
          h("p", { class: "lead", text: "No more calling out 60 names. Take a photo of your class, check the list and save. SnapRoll works offline, right in your classroom." }),
          h("div", { class: "btn-row" },
            h("a", { class: "btn primary big", href: "#/sign-in", text: "Sign in" }),
            h("button", { class: "btn soft big", text: "▶ Try the live demo", onclick: () => document.getElementById("demo").scrollIntoView() })),
          h("div", { class: "trust" }, h("span", { text: "🔒 No photos stored" }), h("span", { text: "📶 Works offline" }), h("span", { text: "⚡ ~13 s per class photo" }))),
        h("div", { class: "scan-card", "aria-hidden": "true" },
          h("div", { class: "scan-photo" },
            row("16%", [person(26, "2304 Rohan"), person(26, "2311 Kavya"), person(26, "Unknown 1", true), person(26, "2308 Meera")]),
            row("52%", [person(40, "2301 Aarav"), person(40, "2302 Diya"), person(40, "2306 Ananya")]),
            h("div", { class: "scan-line" })),
          h("div", { class: "scan-stats" },
            h("div", {}, h("b", { text: "6 / 7" }), h("span", { text: "recognised" })),
            h("div", {}, h("b", { text: "1" }), h("span", { text: "to confirm" })),
            h("div", {}, h("b", { text: "0" }), h("span", { text: "proxies" })))))),
      h("section", { class: "stats-band" }, h("div", { class: "inner" },
        h("div", {}, h("b", { text: "90.9%" }), h("span", { text: "accuracy on the public LFW benchmark" })),
        h("div", {}, h("b", { text: "~13 s" }), h("span", { text: "to scan a full class photo" })),
        h("div", {}, h("b", { text: "0" }), h("span", { text: "photos stored, ever" })),
        h("div", {}, h("b", { text: "100%" }), h("span", { text: "offline, on your own laptop" })))),
      h("section", { class: "section", id: "features" }, h("div", { class: "inner" },
        h("div", { class: "section-head" }, h("div", { class: "kicker", text: "Features" }), h("h2", { text: "Everything a class needs" }),
          h("p", { text: "Built for real classrooms: big classes, bad light, back benches and the occasional proxy." })),
        h("div", { class: "grid-3" }, features.map(([icon, title, text]) =>
          h("article", { class: "feature" }, h("div", { class: "icon", text: icon }), h("h3", { text: title }), h("p", { text })))))),
      h("section", { class: "section alt", id: "how" }, h("div", { class: "inner" },
        h("div", { class: "section-head" }, h("div", { class: "kicker", text: "How it works" }), h("h2", { text: "Start in 4 easy steps" })),
        h("div", { class: "grid-4" }, steps.map(([title, text], i) =>
          h("div", { class: "step" }, h("div", { class: "num", text: i + 1 }), h("h3", { text: title }), h("p", { text })))))),
      h("section", { class: "section privacy", id: "privacy" }, h("div", { class: "inner" },
        h("div", {}, h("div", { class: "kicker", text: "Privacy first" }), h("h2", { text: "Faces become numbers. Photos are never kept." }),
          h("p", { text: "SnapRoll turns each face into 512 numbers (an embedding) and saves only those. Class photos are used for the scan and then forgotten." })),
        h("ul", {},
          h("li", { text: "🔢 Only face embeddings are stored, never photos" }),
          h("li", { text: "🏠 Runs on this laptop only, nothing goes to the internet" }),
          h("li", { text: "🔐 Teachers sign in with email, teacher ID and a 6-digit PIN" }),
          h("li", { text: "📜 Every change is recorded in the Edit History" })))),
      h("section", { class: "section demo-band", id: "demo" }, h("div", { class: "inner" },
        h("div", { class: "demo-card" }, h("div", { class: "kicker", text: "Live demo" }), h("h2", { text: "Look around with sample data" }),
          h("p", { class: "muted", text: "30 made-up students, a timetable and 4 weeks of attendance. The demo uses a separate database, so real data is never touched." }),
          demoButtons()))),
      h("footer", { class: "site-footer" }, h("div", { class: "inner" },
        h("span", { text: "🎓 SnapRoll · Smart Attendance System using Face Recognition" }),
        h("span", {}, h("a", { href: "#/sign-in", text: "Sign in" }), " · ", h("a", { href: "#/sign-up", text: "Create account" })))));
  }

  async function startDemo(button, role) {
    await withButton(button, async () => {
      const close = busy("Preparing the demo (the first time each day takes a few seconds)…");
      try { await api.post("/api/demo", { role }); } finally { close(); }
      await moveTo(role === "teacher" ? "#/home" : "#/mine");
      toast("🎬 Demo mode: sample data only. Real data is not touched.", "info");
    });
  }

  function viewSignIn() {
    let role = "teacher";
    const formBox = h("div");
    const tabs = h("div", { class: "tabs", role: "tablist" });
    const drawTabs = () => {
      clear(tabs).append(
        h("button", { class: role === "teacher" ? "on" : "", role: "tab", text: "👩‍🏫 Teacher", onclick: () => { role = "teacher"; drawTabs(); } }),
        h("button", { class: role === "student" ? "on" : "", role: "tab", text: "🎓 Student", onclick: () => { role = "student"; drawTabs(); } }));
      clear(formBox).append(role === "teacher" ? teacherForm() : studentForm());
    };
    function teacherForm() {
      const email = h("input", { type: "email", placeholder: "name@college.edu", autocomplete: "username", required: true });
      const id = h("input", { type: "password", placeholder: "e.g. T1001", autocomplete: "off", required: true });
      const button = h("button", { class: "btn primary big", type: "submit", text: "Next →" });
      return h("form", { onsubmit: (e) => { e.preventDefault(); withButton(button, async () => {
        await api.post("/api/sign-in/teacher", { email: email.value, teacher_id: id.value }); await boot(); }); } },
        state.me.has_teachers ? null : note("warn", "No teachers are on the allowed list yet. The admin adds them in PowerShell: python teachers_list.py add TEACHER_ID EMAIL \"Full name\""),
        h("div", { class: "form-grid" }, field("College email", email), field("Teacher ID", id)),
        h("div", { class: "btn-row" }, button),
        h("p", { class: "muted", text: "Step 1 of 2. Next you type your 6-digit PIN." }));
    }
    function studentForm() {
      const roll = h("input", { type: "text", autocomplete: "username", required: true });
      const password = h("input", { type: "password", autocomplete: "current-password", required: true });
      const button = h("button", { class: "btn primary big", type: "submit", text: "Sign in" });
      return h("form", { onsubmit: (e) => { e.preventDefault(); withButton(button, async () => {
        await api.post("/api/sign-in/student", { roll: roll.value, password: password.value }); await moveTo("#/mine"); }); } },
        h("div", { class: "form-grid" }, field("Roll number", roll), field("Password", password)),
        h("div", { class: "btn-row" }, button, h("a", { href: "#/sign-up", text: "New student? Create your account" })));
    }
    drawTabs();
    return h("main", { class: "auth-wrap" }, h("div", { class: "auth-card" },
      h("h1", { text: "Welcome back 👋" }), h("p", { class: "muted", text: "Choose who you are, then sign in." }), tabs, formBox));
  }

  function renderPin() {
    const me = state.me;
    clear(root).append(siteHeader());
    const pin = h("input", { type: "password", inputmode: "numeric", maxlength: me.pin_length, class: "pin-input", autocomplete: "off", required: true });
    const repeat = h("input", { type: "password", inputmode: "numeric", maxlength: me.pin_length, class: "pin-input", autocomplete: "off" });
    const button = h("button", { class: "btn primary big", type: "submit", text: me.has_pin ? "Sign in" : "Save PIN and sign in" });
    const form = h("form", { onsubmit: (e) => { e.preventDefault(); withButton(button, async () => {
      await api.post("/api/sign-in/pin", { pin: pin.value, repeat: repeat.value }); await moveTo("#/home"); }); } },
      field(me.has_pin ? "6-digit PIN" : "New PIN", pin),
      me.has_pin ? null : field("Repeat the PIN", repeat),
      me.has_pin ? null : h("p", { class: "muted", text: `🔑 PIN rule: ${me.pin_rule}.` }),
      h("div", { class: "btn-row" }, button,
        h("button", { class: "btn ghost", type: "button", text: "Use a different email", onclick: async () => { await api.post("/api/sign-in/cancel-pin"); await boot(); } })),
      me.has_pin ? h("p", { class: "muted", text: `Forgot your PIN? Ask the admin to run: python teachers_list.py reset-pin ${me.id}` }) : null);
    root.append(h("main", { class: "auth-wrap" }, h("div", { class: "auth-card" },
      h("h1", { text: me.has_pin ? `🔢 Hi ${me.name}, enter your PIN` : "🔢 Create your PIN" }),
      me.has_pin ? null : h("p", { text: "Welcome! This is your first sign-in. Make a 6-digit PIN. You need it every time, so nobody can sign in with only your email and teacher ID." }),
      form)));
    setTimeout(() => pin.focus(), 50);
  }

  function viewSignUp() {
    const f = {
      roll: h("input", { type: "text", required: true }), name: h("input", { type: "text", required: true }),
      email: h("input", { type: "email", placeholder: "name@college.edu", required: true }),
      department: h("input", { type: "text", list: "departments", placeholder: "Choose or type", required: true }),
      year: select([["", "Choose"], ["1", "Year 1"], ["2", "Year 2"], ["3", "Year 3"], ["4", "Year 4"]], ""),
      password: h("input", { type: "password", autocomplete: "new-password", required: true }),
      repeat: h("input", { type: "password", autocomplete: "new-password", required: true }),
    };
    const departments = h("datalist", { id: "departments" }, ["CSE", "IT", "AI & DS", "ECE", "EEE", "MECH", "CIVIL", "Science & Humanities"].map((d) => h("option", { value: d })));
    const button = h("button", { class: "btn primary big", type: "submit", text: "Create account" });
    const form = h("form", { onsubmit: (e) => { e.preventDefault(); withButton(button, async () => {
      const body = {}; for (const [k, el] of Object.entries(f)) body[k] = el.value;
      await api.post("/api/sign-up", body); await moveTo("#/mine"); toast("Welcome! Your account is ready."); }); } },
      h("div", { class: "form-grid" }, field("Roll number", f.roll), field("Full name", f.name, "as registered")),
      h("div", { class: "form-grid" }, field("College email", f.email)),
      h("div", { class: "form-grid" }, field("Department", f.department), field("Year", f.year)), departments,
      h("div", { class: "form-grid" }, field("Create a password", f.password), field("Repeat the password", f.repeat)),
      h("p", { class: "muted", text: `🔑 Password rule: ${state.me.password_rule}.` }),
      h("div", { class: "btn-row" }, button));
    return h("main", { class: "auth-wrap" }, h("div", { class: "auth-card wide" },
      h("h1", { text: "✨ Create your student account" }),
      note("info", "👩‍🏫 Teachers do not need an account: just Sign in with your college email, teacher ID and PIN."),
      h("p", { text: "Your teacher must register your face first. Then type your roll number and name exactly as your teacher registered them." }),
      form));
  }

  // ================================================================ app shell
  function renderShell(name) {
    const me = state.me;
    const pages = me.role === "teacher" ? TEACHER_PAGES : STUDENT_PAGES;
    if (!me.pages.includes(name)) { name = me.pages[0]; history.replaceState(null, "", `#/${name}`); }
    const [icon, title, sub, view] = pages[name];
    document.title = `${title} · SnapRoll`;
    const sidebar = h("aside", { class: "sidebar", "aria-label": "Menu" },
      h("a", { class: "logo", href: `#/${me.pages[0]}` }, h("img", { src: "/favicon.ico", alt: "" }), "SnapRoll"),
      me.demo ? h("div", { class: "demo-badge" }, h("b", { text: "🎬 Demo mode. " }), "Sample data only. Your real data is not touched.") : null,
      h("nav", {}, me.pages.map((p) => h("a", { class: `nav-item ${p === name ? "on" : ""}`, href: `#/${p}`, "aria-current": p === name ? "page" : null },
        h("span", { class: "ico", text: pages[p][0] }), pages[p][1]))),
      h("div", { class: "me" },
        h("b", { text: `${me.role === "teacher" ? "👩‍🏫" : "🎓"} ${me.name}` }),
        h("small", { class: "muted", text: me.role === "teacher" ? `Teacher · ${me.id}` : `Student · ${me.id} · ${me.section}` }),
        h("div", { class: "btn-row" },
          themeButton(),
          me.demo ? h("button", { class: "btn small", text: "🔄 Reset demo", onclick: (e) => withButton(e.target, async () => { await api.post("/api/demo/reset"); toast("Demo data rebuilt."); state.classes = null; render(); }) }) : null,
          h("button", { class: "btn small", text: me.demo ? "🚪 Leave demo" : "🚪 Log out", onclick: async () => { await api.post("/api/sign-out"); await moveTo("#/"); } }))));
    const main = h("div", { class: "page" });
    const shell = h("div", { class: "shell" }, sidebar, h("div", { class: "main" },
      h("div", { class: "topbar" }, h("button", { class: "btn small", "aria-label": "Open menu", text: "☰", onclick: () => sidebar.classList.toggle("open") }),
        h("b", { text: `${icon} ${title}` })),
      main));
    sidebar.addEventListener("click", (e) => { if (e.target.closest("a")) sidebar.classList.remove("open"); });
    clear(root).append(shell);
    main.append(h("div", { class: "page-head" }, h("h1", { text: `${icon} ${title}` }), h("p", { text: sub })));
    const content = h("div", {}, skeleton());
    main.append(content);
    window.scrollTo(0, 0);
    Promise.resolve().then(() => view(content)).catch((error) => { clear(content); report(error); content.append(note("bad", error.message || "Could not load this page.")); });
  }

  async function needClasses(box) {
    const c = await classes();
    if (!c.sections.length) { clear(box).append(note("warn", c.message)); return null; }
    return c;
  }

  // ================================================================ teacher pages
  async function pageHome(box) {
    const d = await api.get("/api/t/home");
    clear(box);
    if (d.message) return box.append(note("warn", d.message));
    if (d.od_requests) box.append(note("warn", `📝 ${d.od_requests} OD request(s) from students are waiting for you. `,
      h("a", { href: "#/od", text: "Open On Duty (OD)" })));
    box.append(h("h2", { text: `Today, ${fmtDate(today())}` }),
      cards([["👥 My students", d.students, "rust"], ["📚 My classes", d.classes, "mauve"],
        ["🗓️ Classes today", d.classes_today, "peach"], ["✅ Attendance today", pctText(d.attendance_today), "coral"]]),
      h("div", { class: "btn-row" },
        h("a", { class: "btn primary big", href: "#/take", text: "📸 Take attendance" }),
        h("a", { class: "btn big", href: "#/register", text: "🧑‍🎓 Register a student" }),
        h("a", { class: "btn big", href: "#/dashboard", text: "📊 Open dashboard" })),
      panel("Today's classes", d.today.length ? table({ columns: [
        { key: "section", label: "Section" }, { key: "subject", label: "Subject" },
        { key: "present", label: "Present", num: true }, { key: "od", label: "OD", num: true }, { key: "absent", label: "Absent", num: true }],
      rows: d.today }).el : note("info", "No attendance taken today.")));
  }

  async function pageTake(box) {
    const c = await needClasses(box); if (!c) return;
    clear(box);
    const now = c.now;
    let list = null, scan = null;
    const picker = classPicker(c, { initial: now ? { section: now.section, subject: now.subject } : {}, onchange: () => loadList() });
    const dateInput = h("input", { type: "date", value: today(), max: today(), onchange: () => loadList() });
    const nowNote = h("div");
    const listInfo = h("div");
    const photos = photoPicker({ max: state.me.max_photos, label: `Class photos (up to ${state.me.max_photos})`,
      hint: "A big class rarely fits in one photo: take the left side, the right side and the back rows. Each student is counted once." });
    const thorough = checkbox("Thorough scan (finds more back-row faces in big photos, slower)", true);
    const spoof = checkbox("Check for proxy attempts (printed photos / phone screens)", true);
    const strictValue = h("b", { text: state.me.match_default.toFixed(2) });
    const strict = h("input", { type: "range", min: 0.2, max: 0.6, step: 0.01, value: state.me.match_default, oninput: () => { strictValue.textContent = Number(strict.value).toFixed(2); } });
    const find = h("button", { class: "btn primary big", text: "🔍 Find students", onclick: () => runScan() });
    const results = h("div");
    const approved = new Set();     // rolls the teacher approved from the QR check-in
    let review = null;
    const qr = qrPanel({ choice: () => choice(), names: () => Object.fromEntries(((list && list.students) || []).map((st) => [st.roll, st.name])),
      onapprove: (rolls) => {
        rolls.forEach((r) => approved.add(r));
        if (review) { rolls.forEach((r) => review.tick(r, true)); toast(`${rolls.length} student(s) ticked as present in the review list.`); }
        else toast(`${rolls.length} student(s) approved. Add class photos and click Find students, or save with QR check-ins only.`, "info", 8000);
        drawQrOnly();
      } });
    const qrOnly = h("div");
    function drawQrOnly() {
      clear(qrOnly);
      if (scan || !approved.size || !list || !list.students.length) return;
      const { section, subject, date } = choice();
      const btn = h("button", { class: "btn small", text: `💾 Save with QR check-ins only (${approved.size} present)`, onclick: () => withButton(btn, async () => {
        if (!confirm(`Save ${subject}, ${section}, ${fmtDate(date)} with only the ${approved.size} approved student(s) present and everyone else absent?`)) return;
        const status = Object.fromEntries(list.students.map((st) => [st.roll, approved.has(st.roll) ? "Present" : "Absent"]));
        done(await api.post("/api/t/save", { section, subject, date, status }));
        approved.clear(); drawQrOnly(); loadList();
      }) });
      qrOnly.append(h("div", { class: "btn-row" }, btn, h("small", { class: "muted", text: "No class photo needed." })));
    }

    function choice() { return { ...picker.value(), date: dateInput.value }; }
    async function loadList() {
      const { section, subject, date } = choice();
      clear(nowNote);
      if (now && section === now.section && subject === now.subject)
        nowNote.append(note("good", `⏰ Filled in from the timetable: ${subject}, ${section}, ${now.start} - ${now.end}${now.room ? ", " + now.room : ""}.`));
      try { list = await api.get("/api/t/class-list", { section, subject, date }); } catch (error) { return report(error); }
      clear(listInfo);
      if (!list.students.length) listInfo.append(note("warn", `No students in ${section} yet. Open Register Student first.`));
      else listInfo.append(h("p", { class: "muted", text: `${list.students.length} student(s) in ${section}.` }));
      if (list.exists) listInfo.append(note("warn", `${subject} in ${section} already has attendance for ${fmtDate(date)}. Saving replaces it (the changes are kept in the Edit History).`));
      if (scan) drawResults();
      drawQrOnly();
    }
    async function runScan() {
      const files = photos.files();
      if (!files.length) return toast("Add at least one class photo first.", "error");
      const form = new FormData();
      const { section } = choice();
      form.append("section", section); form.append("threshold", strict.value);
      form.append("thorough", thorough.box.checked); form.append("anti_spoofing", spoof.box.checked);
      files.forEach((f) => form.append("photos", f, f.name));
      await withButton(find, async () => {
        const close = busy(files.length > 1 ? `Looking at every face in ${files.length} photos… about 10-15 seconds per photo.` : "Looking at every face… this can take up to 15 seconds.");
        try { scan = await api.form("/api/t/scan", form); scan.section = section; } finally { close(); }
        drawResults();
        results.scrollIntoView({ behavior: "smooth" });
      });
    }
    function drawResults() {
      clear(results);
      review = null;
      if (!scan) return;
      const { section, subject, date } = choice();
      if (scan.section !== section) return results.append(note("info", "You changed the section. Click Find students again."));
      // photos
      const img = h("img", { class: "result-photo", src: scan.pictures[0], alt: "Class photo with a box on every face" });
      const tabs = h("div", { class: "photo-tabs" });
      if (scan.pictures.length > 1) scan.pictures.forEach((p, i) => tabs.append(h("button", { class: i === 0 ? "on" : "", text: `Photo ${i + 1}`,
        onclick: (e) => { img.src = p; tabs.querySelectorAll("button").forEach((b) => b.classList.remove("on")); e.target.classList.add("on"); } })));
      const recognised = scan.recognised;
      results.append(panel("Scan result", tabs, img, h("p", { class: "muted", text: "Green = recognised, red = unknown, orange = possible proxy." }),
        cards([["🙂 Faces found", scan.faces, "mauve"], ["✅ Students recognised", Object.keys(recognised).length, "good"],
          ["❓ Unknown", scan.unknown.length, "coral"], ["⚠️ Possible proxy", scan.spoofs.length, "rust"], ["⏱️ Scan time", `${Math.round(scan.seconds)} s`, "peach"]]),
        scan.twice ? note("info", `📷 ${scan.twice} face(s) were the same student in another photo, so they were counted once.`) : null,
        scan.spoofs.map((sp) => note("warn", `Possible proxy: a face that looks like ${sp ? `${sp.name} (${sp.roll})` : "an unknown person"} seems to be a photo or screen, so it was not counted. Please check.`)),
        scan.too_small ? h("p", { class: "muted", text: `${scan.too_small} face(s) were too small for the proxy check.` }) : null,
        scan.dark ? note("info", `💡 ${scan.dark} face(s) are in poor light, so SnapRoll used stricter matching for them. Please check their names, or retake the photo with more light.`) : null));

      const students = (list && list.students) || [];
      const names = Object.fromEntries(students.map((st) => [st.roll, st.name]));
      const assigned = {};          // face number -> roll
      if (scan.unknown.length) {
        const choices = [["", "Not a student / skip"]].concat(students.filter((st) => !(st.roll in recognised)).map((st) => [st.roll, `${st.roll} - ${st.name}`]));
        results.append(panel("❓ Who is this?",
          h("p", { text: "Pick the student for any unknown face. SnapRoll marks them present and learns this look (new beard, haircut or glasses), so it recognises them next time." }),
          scan.photos > 1 ? h("p", { class: "muted", text: "With several photos, the same person can show up in two of them. Picking the same student for faces in different photos is fine." }) : null,
          h("div", { class: "faces" }, scan.unknown.map((u) => h("div", { class: "face" },
            h("img", { src: u.crop, alt: `Unknown face ${u.number}` }),
            h("b", { text: `Unknown ${u.number}${scan.photos > 1 ? ` · photo ${u.photo}` : ""}` }),
            select(choices, "", (roll) => {
              const old = assigned[u.number];
              if (roll) assigned[u.number] = roll; else delete assigned[u.number];
              if (roll) review.tick(roll, true);
              if (old && !Object.values(assigned).includes(old)) review.tick(old, false);
            }))))));
      }
      const initial = students.filter((st) => st.roll in recognised || approved.has(st.roll)).map((st) => st.roll);
      const presentCount = h("b");
      review = table({
        rows: students, select: { key: "roll", label: "Present", initial }, search: "🔍 Find a student…",
        onselect: (set) => { presentCount.textContent = `${set.size} of ${students.length} present`; },
        columns: [{ key: "roll", label: "Roll" }, { key: "name", label: "Name" },
          { key: "od", label: "OD", render: (r) => (r.od ? h("span", { class: "pill od", text: `🏅 ${r.od}` }) : "") },
          { key: "distance", label: "Match", num: true, render: (r) => (r.roll in recognised ? recognised[r.roll].toFixed(2) : approved.has(r.roll) ? "📱 QR" : "") }],
      });
      presentCount.textContent = `${initial.length} of ${students.length} present`;
      const save = h("button", { class: "btn primary big", text: "💾 Save attendance", onclick: () => withButton(save, async () => {
        const photoOf = {};
        for (const [number, roll] of Object.entries(assigned)) {
          const face = scan.unknown.find((u) => String(u.number) === number);
          const key = `${roll}:${face.photo}`;
          if (photoOf[key]) throw new Error(`${names[roll]} was picked for two faces in the same photo. Please fix it.`);
          photoOf[key] = true;
        }
        const status = Object.fromEntries(students.map((st) => [st.roll, review.chosen.has(st.roll) ? "Present" : "Absent"]));
        const result = await api.post("/api/t/save", { section, subject, date, status, assigned, scan_id: scan.id });
        done(result); scan = null; review = null; approved.clear(); photos.clear(); drawResults(); loadList(); window.scrollTo({ top: 0, behavior: "smooth" });
      }) });
      results.append(panel("Review before saving",
        h("p", { text: "Tick or untick Present to correct any mistake. Match: 0 = perfect, close to the limit = double-check." }),
        students.some((st) => st.od) ? note("info", "Students with an event in the OD column are on duty. Leave them unticked if they are not in class. It still counts as attended.") : null,
        review.el, h("div", { class: "btn-row" }, save, presentCount, h("small", { class: "muted", text: `${subject} · ${section} · ${fmtDate(date)}` }))));
    }

    box.append(
      panel(null, h("div", { class: "form-grid" }, picker.fields, field("Date", dateInput)), nowNote, listInfo),
      panel("📷 Photos", photos.el,
        h("details", { class: "more" }, h("summary", { text: "Recognition settings" }), thorough.el, spoof.el,
          field(h("span", {}, "Match strictness (lower = stricter): ", strictValue), strict),
          h("p", { class: "muted", text: "0.40 is the tested best balance. Faces in poor light automatically get a stricter 0.38." })),
        h("div", { class: "btn-row" }, find, state.me.engine_ready ? null : h("small", { class: "muted", text: "The face engine is still starting; the first scan may take a little longer." }))),
      panel("📱 QR check-in", h("p", { class: "muted", text: "For students the camera missed (mask, bad light, hidden face): they scan a QR code with their phone and sign in. You approve who is really here." }), qr.el, qrOnly),
      results);
    loadList();
  }

  function qrPanel({ choice, names, onapprove }) {
    const el = h("div");
    let id = null, timer = null;
    let picked = new Set();        // kept while the list refreshes every 3 seconds
    const stop = () => { if (timer) clearInterval(timer); timer = null; };
    state.cleanups.push(stop);
    const startBtn = h("button", { class: "btn soft", text: "📱 Start QR check-in", onclick: () => withButton(startBtn, async () => {
      const d = await api.post("/api/t/checkin/start", choice());
      id = d.id; picked = new Set(); draw(d); stop(); timer = setInterval(poll, 3000);
    }) });
    async function poll() {
      if (!document.body.contains(el)) return stop();
      try { draw(await api.get("/api/t/checkin", { id })); } catch (error) { stop(); report(error); }
    }
    function draw(d) {
      clear(el);
      if (d.closed) { stop(); el.append(note("info", `Check-in closed. ${d.students.length} student(s) checked in.`)); }
      const { section, subject } = choice();
      const known = names();
      const t = table({ rows: d.students.map((x) => ({ ...x, name: known[x.roll] || x.name })), empty: "Nobody has checked in yet.",
        select: { key: "roll", label: "Approve", initial: [...picked] }, onselect: (set) => { picked = new Set(set); },
        columns: [{ key: "roll", label: "Roll" }, { key: "name", label: "Name" }, { key: "at", label: "Time" }] });
      const approve = h("button", { class: "btn primary", text: "✅ Mark approved as present", onclick: () => {
        const rolls = [...t.chosen]; if (!rolls.length) return toast("Tick the students who are really in class.", "error"); onapprove(rolls);
      } });
      el.append(h("div", { class: "qr-wrap" },
        d.closed ? null : h("div", { class: "qr-box" },
          h("img", { class: "qr", src: d.qr, alt: "QR code for check-in" }),
          h("small", { class: "muted", text: `New code in ${d.refresh_in}s · closes in ${Math.ceil(d.seconds_left / 60)} min` })),
        h("div", { class: "qr-side" },
          h("p", {}, h("b", { text: `${subject} · ${section}` })),
          d.closed ? null : h("p", { class: "muted" }, "Students on the same Wi-Fi scan the code, or open ", h("code", { text: d.link.split("#")[0] }), "."),
          h("p", {}, h("b", { text: `${d.students.length} checked in` })),
          t.el,
          h("div", { class: "btn-row" }, approve,
            d.closed ? startBtn : h("button", { class: "btn small danger", text: "⏹ Stop check-in", onclick: async () => { await api.post("/api/t/checkin/stop", { id }); poll(); } })))));
    }
    el.append(startBtn);
    return { el };
  }

  async function pageRegister(box) {
    const c = await needClasses(box); if (!c) return;
    clear(box);
    const section = select(c.sections, state.pick.section || c.sections[0], (v) => { state.pick.section = v; });
    const roll = h("input", { type: "text", placeholder: "e.g. 23CS101" });
    const name = h("input", { type: "text", placeholder: "Full name" });
    const photos = photoPicker({ max: 10, label: "Photos (one person in each)", hint: "3 photos if you can: one facing the camera, one turned slightly, and one in classroom light." });
    const consent = checkbox("The student agreed to their face data being stored", false);
    const button = h("button", { class: "btn primary big", text: "✅ Register", onclick: () => withButton(button, async () => {
      const form = new FormData();
      form.append("section", section.value); form.append("roll", roll.value); form.append("name", name.value);
      form.append("consent", consent.box.checked);
      photos.files().forEach((f) => form.append("photos", f, f.name));
      const close = busy("Reading the photos…");
      let result; try { result = await api.form("/api/t/register", form); } finally { close(); }
      done(result); roll.value = ""; name.value = ""; consent.box.checked = false; photos.clear();
    }) });
    box.append(panel(null,
      h("p", {}, "Photos are not stored, only numbers describing the face. ", h("b", { text: "Add 3 photos if you can." })),
      h("div", { class: "form-grid" }, field("Section", section), field("Roll number", roll), field("Full name", name))),
      panel("Photos", photos.el, h("div", { class: "btn-row" }, consent.el), h("div", { class: "btn-row" }, button)));
  }

  const SUMMARY_COLUMNS = () => [
    { key: "roll", label: "Roll" }, { key: "name", label: "Name" },
    { key: "classes", label: "Classes", num: true }, { key: "present", label: "Present", num: true }, { key: "od", label: "OD", num: true },
    { key: "percentage", label: "Attendance %", render: (r) => pctBar(r.percentage), csv: (r) => r.percentage },
    { key: "advice", label: `To stay at ${LOW()}%` }];

  async function pageDashboard(box) {
    const c = await needClasses(box); if (!c) return;
    clear(box);
    const out = h("div");
    const picker = classPicker(c, { allSubjects: true, onchange: () => load() });
    box.append(panel(null, h("div", { class: "form-grid" }, picker.fields)), out);
    async function load() {
      clear(out).append(skeleton());
      const { section, subject } = picker.value();
      let d; try { d = await api.get("/api/t/dashboard", { section, subject }); } catch (error) { clear(out); return report(error); }
      clear(out);
      if (d.empty) return out.append(note("info", `No attendance saved yet for ${section}.`));
      out.append(cards([["👥 Students", d.cards.students, "rust"], ["🗓️ Classes held", d.cards.classes, "mauve"],
        ["📈 Average attendance", pctText(d.cards.average), "coral"], [`⚠️ Below ${LOW()}%`, d.cards.low, d.cards.low ? "bad" : "good"]]));
      const lowPanel = panel(`Students below ${LOW()}%`);
      if (!d.low.length) lowPanel.append(note("good", "Nobody is below the limit."));
      else {
        lowPanel.append(table({ columns: SUMMARY_COLUMNS(), rows: d.low }).el);
        lowPanel.append(emailBox(d, section, subject));
      }
      out.append(lowPanel);
      if (d.falling && d.falling.length) out.append(fallingPanel(d));
      out.append(panel("All students", table({ columns: SUMMARY_COLUMNS(), rows: d.summary, search: "🔍 Search by name or roll number" }).el));
      const charts = h("div", { class: d.by_subject.length ? "cols-2" : "" });
      if (d.by_subject.length) charts.append(panel("Attendance by subject", barChart(d.by_subject, { horizontal: true })));
      charts.append(panel("Attendance by date", barChart(d.by_date.map((x) => ({ ...x, short: fmtDate(x.label, false) }))),
        d.more_dates ? h("p", { class: "muted", text: "Showing the last 14 days with classes." }) : null));
      out.append(charts);
      out.append(panel("Download", h("div", { class: "btn-row" },
        csvButton("Summary (CSV)", "attendance_summary.csv", SUMMARY_COLUMNS(), d.summary),
        csvButton("All records (CSV)", "attendance_records.csv", ["date", "section", "subject", "roll", "name", "status"].map((k) => ({ key: k, label: k })), d.records))));
    }
    load();
  }

  // Students whose attendance dropped a lot in the last 2 weeks: a warning
  // before they fall below the limit.
  function fallingPanel(d) {
    return panel(`📉 Attendance is falling (${d.falling.length})`,
      h("p", { class: "muted", text: `Much lower in the last ${d.trend_days} days than before. Talk to them early, before they fall below ${LOW()}%.` }),
      table({ columns: [
        { key: "roll", label: "Roll" }, { key: "name", label: "Name" },
        { key: "before", label: "Before", render: (r) => pctText(r.before), csv: (r) => r.before },
        { key: "recent", label: `Last ${d.trend_days} days`, render: (r) => h("b", { class: "down", text: pctText(r.recent) }), csv: (r) => r.recent },
        { key: "drop", label: "Change", render: (r) => h("span", { class: "trend-down", text: `▼ ${Number(r.drop).toFixed(1)}` }), csv: (r) => -r.drop },
        { key: "overall", label: "Overall", render: (r) => pctBar(r.overall), csv: (r) => r.overall },
      ], rows: d.falling }).el);
  }

  function emailBox(d, section, subject) {
    const wrap = h("details", { class: "more" }, h("summary", { text: `📧 Email these ${d.low.length} student(s) an alert` }));
    const e = d.email;
    if (e.demo) return add(wrap, [note("info", "Emails are turned off in demo mode, because the demo students are made up. Sign in normally to send real alerts.")]);
    if (e.error) return add(wrap, [note("bad", e.error)]);
    if (!e.ready) return add(wrap, [note("info", h("span", { class: "pre", text: e.help }))]);
    const withEmail = d.low.filter((r) => r.email).map((r) => r.roll);
    const send = h("button", { class: "btn accent" });
    const count = (set) => { send.textContent = `Send ${set.size} email(s)`; send.disabled = !set.size; };
    const t = table({ rows: d.low, select: { key: "roll", label: "Send", initial: withEmail, disabled: (r) => !r.email }, onselect: count,
      columns: [{ key: "roll", label: "Roll" }, { key: "name", label: "Name" }, { key: "percentage", label: "Attendance %", render: (r) => pctText(r.percentage) },
        { key: "email", label: "Email", render: (r) => r.email || h("span", { class: "muted", text: "no account yet" }) }, { key: "last_alert", label: "Last alert" }] });
    count(t.chosen);
    send.addEventListener("click", () => withButton(send, async () => {
      const close = busy("Sending…");
      try { done(await api.post("/api/t/alerts", { section, subject, rolls: [...t.chosen] })); } finally { close(); }
      render();
    }));
    return add(wrap, [h("p", {}, "Sent from ", h("b", { text: e.address }), ". Students without an account have no email, so they cannot get an alert."), t.el, h("div", { class: "btn-row" }, send)]);
  }

  function studentDetail(d, { history, roll } = {}) {
    const out = h("div");
    if (d.empty) return add(out, [note("info", "No attendance saved yet.")]);
    out.append(cards([["🗓️ Classes", d.classes, "mauve"], ["✅ Present", d.present, "good"], ["🏅 OD", d.od, "peach"],
      ["❌ Absent", d.absent, "rust"], ["Attendance", pctText(d.percentage), d.low ? "bad" : "good"]]));
    out.append(d.low ? note("bad", `Below ${LOW()}%. ${d.advice} class(es) in a row to reach it.`)
      : note("good", `At or above ${LOW()}%. ${d.advice} class(es) and still stay there.`));
    out.append(panel("By subject", table({ rows: d.subjects, columns: [
      { key: "subject", label: "Subject" }, { key: "classes", label: "Classes", num: true }, { key: "present", label: "Present", num: true },
      { key: "od", label: "OD", num: true }, { key: "percentage", label: "Attendance %", render: (r) => pctBar(r.percentage) },
      { key: "advice", label: `To stay at ${LOW()}%` }] }).el));
    if (history) {
      const cols = [{ key: "date", label: "Date", render: (r) => fmtDate(r.date), csv: (r) => r.date }, { key: "subject", label: "Subject" },
        { key: "status", label: "Status", render: (r) => statusPill(r.status), csv: (r) => r.status }];
      out.append(panel("History", table({ rows: d.history, columns: cols }).el,
        h("div", { class: "btn-row" }, csvButton("Download this report (CSV)", `attendance_${roll}.csv`, cols, d.history))));
    }
    return out;
  }

  async function pageReport(box) {
    const c = await needClasses(box); if (!c) return;
    clear(box);
    const out = h("div");
    const studentBox = h("div");
    let section = state.pick.section && c.sections.includes(state.pick.section) ? state.pick.section : c.sections[0];
    const sectionSel = select(c.sections, section, (v) => { section = state.pick.section = v; loadStudents(); });
    box.append(panel(null, h("div", { class: "form-grid" }, field("Section", sectionSel), studentBox)), out);
    async function loadStudents() {
      const d = await api.get("/api/t/report", { section });
      clear(studentBox); clear(out);
      if (!d.students.length) return out.append(note("info", `No students in ${section} yet. Open Register Student first.`));
      const sel = select(d.students.map((st) => [st.roll, `${st.roll} - ${st.name}`]), d.students[0].roll, (v) => show(v));
      studentBox.append(field("Student", sel));
      show(d.students[0].roll);
    }
    async function show(roll) {
      clear(out).append(skeleton());
      try { const d = await api.get("/api/t/report", { section, roll }); clear(out).append(studentDetail(d.detail, { history: true, roll })); }
      catch (error) { clear(out); report(error); }
    }
    loadStudents().catch(report);
  }

  async function pageEdit(box) {
    const { options } = await api.get("/api/t/edit/options");
    clear(box);
    const sections = Object.keys(options).sort();
    if (!sections.length) return box.append(note("info", "No attendance saved yet for your classes."));
    const sel = { section: sections[0] };
    const picks = h("div", { class: "form-grid" });
    const out = h("div");
    const draw = () => {
      const subjects = Object.keys(options[sel.section]).sort();
      if (!subjects.includes(sel.subject)) sel.subject = subjects[0];
      const dates = [...options[sel.section][sel.subject]].sort().reverse();
      if (!dates.includes(sel.date)) sel.date = dates[0];
      clear(picks).append(
        field("Section", select(sections, sel.section, (v) => { sel.section = v; draw(); })),
        field("Subject", select(subjects, sel.subject, (v) => { sel.subject = v; draw(); })),
        field("Date", select(dates.map((d) => [d, fmtDate(d)]), sel.date, (v) => { sel.date = v; draw(); })));
      load();
    };
    async function load() {
      clear(out).append(skeleton());
      const d = await api.get("/api/t/edit", sel);
      clear(out);
      const t = table({ rows: d.rows, select: { key: "roll", label: "Present", initial: d.rows.filter((r) => r.present).map((r) => r.roll) },
        columns: [{ key: "roll", label: "Roll" }, { key: "name", label: "Name" }, { key: "od", label: "OD", render: (r) => (r.od ? h("span", { class: "pill od", text: `🏅 ${r.od}` }) : "") }] });
      const save = h("button", { class: "btn primary", text: "💾 Save changes", onclick: () => withButton(save, async () => {
        done(await api.post("/api/t/edit/save", { ...sel, status: Object.fromEntries(d.rows.map((r) => [r.roll, t.chosen.has(r.roll) ? "Present" : "Absent"])) }));
      }) });
      const sure = checkbox("Yes, I am sure", false, (on) => { del.disabled = !on; });
      const del = h("button", { class: "btn danger", text: "🗑️ Delete class", disabled: true, onclick: () => withButton(del, async () => {
        done(await api.post("/api/t/edit/delete", sel)); render();
      }) });
      out.append(panel(null, t.el, h("div", { class: "btn-row" }, save, h("small", { class: "muted", text: "Every change is recorded in the 📜 Edit History with your name." }))),
        h("details", { class: "more" }, h("summary", { text: "Delete this class" }),
          h("p", { text: "Use this if attendance was saved under the wrong subject or date." }), sure.el, h("div", { class: "btn-row" }, del)));
    }
    box.append(panel(null, picks), out);
    draw();
  }

  async function pageOD(box) {
    const [d, req] = await Promise.all([api.get("/api/t/od"), api.get("/api/t/od-requests")]);
    clear(box);
    box.append(odRequestsPanel(req));
    if (!d.students.length) return box.append(note("info", "No students in your sections yet. Open Register Student first."));
    const chosen = new Set();
    const listBox = h("div", { class: "list-check" });
    const search = h("input", { type: "search", placeholder: "🔍 Find students…", oninput: () => drawList() });
    const drawList = () => {
      clear(listBox);
      const q = search.value.trim().toLowerCase();
      for (const st of d.students.filter((x) => !q || `${x.roll} ${x.name}`.toLowerCase().includes(q))) {
        const cb = checkbox(`${st.roll} - ${st.name} (${st.section})`, chosen.has(st.roll), (on) => { on ? chosen.add(st.roll) : chosen.delete(st.roll); });
        listBox.append(cb.el);
      }
    };
    drawList();
    const event = h("input", { type: "text", placeholder: "Inter-college football match" });
    const start = h("input", { type: "date", value: today() });
    const end = h("input", { type: "date", value: today() });
    const give = h("button", { class: "btn primary", text: "🏅 Give OD", onclick: () => withButton(give, async () => {
      done(await api.post("/api/t/od/give", { rolls: [...chosen], event: event.value, start: start.value, end: end.value })); render();
    }) });
    box.append(panel("Give OD", h("p", { class: "muted", text: "Classes a student misses on these dates count as attended. This also works for classes you already saved, and for future dates." }),
      field("Students", h("div", {}, search, listBox)),
      h("div", { class: "form-grid" }, field("Sport or event", event), field("From", start), field("To (included)", end)),
      h("div", { class: "btn-row" }, give)));
    const cols = [{ key: "roll", label: "Roll" }, { key: "name", label: "Name" }, { key: "section", label: "Section" },
      { key: "event", label: "Sport or event" }, { key: "start_date", label: "From", render: (r) => fmtDate(r.start_date), csv: (r) => r.start_date },
      { key: "end_date", label: "To", render: (r) => fmtDate(r.end_date), csv: (r) => r.end_date }];
    if (!d.od.length) return box.append(panel("OD list", note("info", "No OD given yet.")));
    const t = table({ rows: d.od, columns: cols, select: { key: "id", label: "Remove" }, search: true });
    const remove = h("button", { class: "btn danger", text: "Remove ticked OD", onclick: () => withButton(remove, async () => {
      done(await api.post("/api/t/od/remove", { ids: [...t.chosen] })); render();
    }) });
    box.append(panel("OD list", t.el, h("div", { class: "btn-row" }, remove, csvButton("Download OD list (CSV)", "od_list.csv", cols, d.od))));
  }

  const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  async function pageTimetable(box) {
    const c = await needClasses(box); if (!c) return;
    clear(box);
    const out = h("div");
    const picker = classPicker(c, { onchange: () => load() });
    const day = select(DAYS.map((d, i) => [String(i), d]), "0");
    const start = h("input", { type: "time", value: "09:00", step: 300 });
    const end = h("input", { type: "time", value: "10:00", step: 300 });
    const room = h("input", { type: "text", placeholder: "Room 204 (optional)" });
    const addBtn = h("button", { class: "btn primary", text: "➕ Add to timetable", onclick: () => withButton(addBtn, async () => {
      done(await api.post("/api/t/timetable/add", { ...picker.value(), day: day.value, start: start.value, end: end.value, room: room.value })); load();
    }) });
    box.append(panel("Add a class", h("div", { class: "form-grid" }, picker.fields, field("Day", day), field("Starts", start), field("Ends", end), field("Room", room)),
      h("div", { class: "btn-row" }, addBtn)), out);
    async function load() {
      const { section } = picker.value();
      clear(out).append(skeleton());
      const d = await api.get("/api/t/timetable", { section });
      clear(out);
      if (!d.rows.length) return out.append(panel(`Weekly timetable of ${section}`, note("info", "No classes yet. Add the first class above.")));
      const lastDay = Math.max(5, ...d.rows.map((r) => r.day));
      const week = h("div", { class: "week" });
      week.style.gridTemplateColumns = `repeat(${lastDay + 1}, minmax(0, 1fr))`;
      for (let i = 0; i <= lastDay; i++) week.append(h("div", { class: "day" }, h("h4", { text: DAYS[i] }),
        d.rows.filter((r) => r.day === i).map((r) => h("div", { class: `lesson ${r.mine ? "" : "theirs"}` }, h("b", { text: r.subject }), `${r.start_time}-${r.end_time}${r.room ? " · " + r.room : ""}`))));
      const t = table({ rows: d.rows, select: { key: "id", label: "Remove", disabled: (r) => !r.mine },
        columns: [{ key: "day_name", label: "Day" }, { key: "start_time", label: "Time", render: (r) => `${r.start_time} - ${r.end_time}` },
          { key: "subject", label: "Subject" }, { key: "room", label: "Room" }] });
      const remove = h("button", { class: "btn danger", text: "Remove ticked classes", onclick: () => withButton(remove, async () => {
        done(await api.post("/api/t/timetable/remove", { section, ids: [...t.chosen] })); load();
      }) });
      out.append(panel(`Weekly timetable of ${section}`, week, h("p", { class: "muted", text: "Coral = your subjects. You can only remove classes of your own subjects." })),
        h("details", { class: "more" }, h("summary", { text: "Remove classes" }), t.el, h("div", { class: "btn-row" }, remove)));
    }
    load();
  }

  async function pageManage(box) {
    const d = await api.get("/api/t/manage");
    clear(box);
    const act = async (button, body, after) => withButton(button, async () => {
      done(await api.post("/api/t/manage", body)); state.classes = null; after ? after() : render();
    });
    if (d.full) {
      const newSection = h("input", { type: "text", placeholder: "CSE-A 2nd year" });
      const newSubject = h("input", { type: "text", placeholder: "Machine Learning" });
      const delSection = select(d.sections.map((x) => x.name), d.sections[0] && d.sections[0].name);
      const b1 = h("button", { class: "btn primary", text: "Add section", onclick: () => act(b1, { action: "add_section", name: newSection.value }) });
      const b2 = h("button", { class: "btn danger small", text: "Delete section", onclick: () => act(b2, { action: "delete_section", name: delSection.value }) });
      const b3 = h("button", { class: "btn primary", text: "Add subject", onclick: () => act(b3, { action: "add_subject", name: newSubject.value }) });
      box.append(h("div", { class: "cols-2" },
        panel("Sections", table({ rows: d.sections, columns: [{ key: "name", label: "Section" }, { key: "students", label: "Students", num: true }] }).el,
          h("div", { class: "form-grid" }, field("New section", newSection)), h("div", { class: "btn-row" }, b1),
          h("details", { class: "more" }, h("summary", { text: "Delete an empty section" }), field("Section", delSection), h("div", { class: "btn-row" }, b2))),
        panel("Subjects", h("p", {}, d.subjects.map((x) => h("span", { class: "pill od", text: x })).flatMap((p) => [p, " "])),
          h("div", { class: "form-grid" }, field("New subject", newSubject)), h("div", { class: "btn-row" }, b3))));
    }
    if (!d.students.length) return box.append(note("info", "No students in your sections yet."));
    box.append(panel("Students", table({ rows: d.students, search: true, columns: [
      { key: "roll", label: "Roll" }, { key: "name", label: "Name" }, { key: "section", label: "Section" },
      { key: "photos", label: "Photos", num: true }, { key: "learned", label: "Learned looks", num: true },
      { key: "registered", label: "Registered", render: (r) => fmtDate(r.registered) },
      { key: "login", label: "Student login", render: (r) => (r.login ? h("span", { class: "pill good", text: "✅ Yes" }) : "—") }] }).el));

    const detail = h("div");
    const pick = select(d.students.map((st) => [st.roll, `${st.roll} - ${st.name} (${st.section})`]), d.students[0].roll, (v) => drawStudent(v));
    box.append(panel("Change one student", field("Choose a student", pick), detail));
    function drawStudent(roll) {
      const st = d.students.find((x) => x.roll === roll);
      clear(detail);
      const photos = photoPicker({ max: 10, label: "Add more photos of this student", hint: "More photos = better accuracy." });
      const addBtn = h("button", { class: "btn primary", text: "Add photos", onclick: () => withButton(addBtn, async () => {
        const form = new FormData(); form.append("roll", roll); photos.files().forEach((f) => form.append("photos", f, f.name));
        const close = busy("Reading the photos…");
        try { done(await api.form("/api/t/photos", form)); } finally { close(); }
        render();
      }) });
      detail.append(h("div", { class: "btn-row" }), photos.el, h("div", { class: "btn-row" }, addBtn));
      if (d.full) {
        const others = d.sections.map((x) => x.name).filter((x) => x !== st.section);
        const target = others.length ? select(others, others[0]) : null;
        const move = h("button", { class: "btn", text: "Move student", onclick: () => act(move, { action: "move", roll, section: target.value }) });
        detail.append(h("details", { class: "more" }, h("summary", { text: "Move to another section" }),
          others.length ? [field("New section", target), h("p", { class: "muted", text: "Their old attendance stays in the old section." }), h("div", { class: "btn-row" }, move)]
            : h("p", { text: "Add another section first (above)." })));
      }
      if (st.learned) {
        const forget = h("button", { class: "btn", text: "Forget learned looks", onclick: () => act(forget, { action: "forget", roll }) });
        detail.append(h("details", { class: "more" }, h("summary", { text: `Forget learned looks (${st.learned})` }),
          h("p", { text: "SnapRoll learned these looks from class photos you confirmed. Forget them if this student was ever mixed up with someone else. The registration photos stay." }),
          h("div", { class: "btn-row" }, forget)));
      }
      if (st.login) {
        const reset = h("button", { class: "btn", text: "Remove login", onclick: () => act(reset, { action: "remove_login", roll }) });
        detail.append(h("details", { class: "more" }, h("summary", { text: "Reset this student's login" }),
          h("p", { text: `Login email: ${st.login}. Use this if the student forgot their password. Their attendance is kept, and they can create a new account.` }),
          h("div", { class: "btn-row" }, reset)));
      }
      const sure = checkbox("Yes, I am sure", false, (on) => { del.disabled = !on; });
      const del = h("button", { class: "btn danger", text: "🗑️ Delete student", disabled: true, onclick: () => act(del, { action: "delete", roll, sure: true }) });
      detail.append(h("details", { class: "more" }, h("summary", { text: "Delete this student" }),
        h("p", { text: "This also deletes their face data and all their attendance records." }), sure.el, h("div", { class: "btn-row" }, del)));
    }
    drawStudent(d.students[0].roll);
  }

  async function pageHistory(box) {
    const d = await api.get("/api/t/history");
    clear(box);
    if (!d.rows.length) return box.append(note("info", "Nothing has happened yet."));
    const actions = ["Everything", ...new Set(d.rows.map((r) => r.action))].sort((a, b) => (a === "Everything" ? -1 : b === "Everything" ? 1 : a.localeCompare(b)));
    const teachers = ["Everyone", ...[...new Set(d.rows.map((r) => r.teacher).filter(Boolean))].sort()];
    const f = { action: "Everything", teacher: "Everyone", q: "" };
    const out = h("div");
    const cols = [{ key: "at", label: "When", render: (r) => (r.at || "").replace("T", " ").slice(0, 16), csv: (r) => (r.at || "").replace("T", " ") },
      { key: "teacher", label: "Teacher" }, { key: "action", label: "What" }, { key: "section", label: "Section" }, { key: "subject", label: "Subject" },
      { key: "date", label: "Class date" }, { key: "roll", label: "Roll" }, { key: "name", label: "Student" }, { key: "details", label: "Details" }];
    const draw = () => {
      const q = f.q.toLowerCase();
      const shown = d.rows.filter((r) => (f.action === "Everything" || r.action === f.action) && (f.teacher === "Everyone" || r.teacher === f.teacher)
        && (!q || `${r.roll || ""} ${r.name || ""}`.toLowerCase().includes(q)));
      clear(out).append(h("p", { class: "muted", text: `${shown.length} line(s), newest first. The history cannot be edited from the app.` }),
        table({ rows: shown, columns: cols }).el, h("div", { class: "btn-row" }, csvButton("Download (CSV)", "edit_history.csv", cols, shown)));
    };
    const search = h("input", { type: "search", placeholder: "Roll number or name", oninput: () => { f.q = search.value.trim(); draw(); } });
    box.append(panel(null, h("div", { class: "form-grid" },
      field("What", select(actions, f.action, (v) => { f.action = v; draw(); })),
      field("Teacher", select(teachers, f.teacher, (v) => { f.teacher = v; draw(); })),
      field("🔍 Search", search)), out));
    draw();
  }

  async function pageAccuracy(box) {
    const c = await needClasses(box); if (!c) return;
    clear(box);
    let section = state.pick.section && c.sections.includes(state.pick.section) ? state.pick.section : c.sections[0];
    const truthBox = h("div");
    const result = h("div");
    const runs = h("div");
    const photo = photoPicker({ max: 1, label: "Test photo", hint: "A class photo that was NOT used for registration." });
    const thorough = checkbox("Thorough scan", true);
    const spoof = checkbox("Proxy check", true);
    const strict = h("input", { type: "range", min: 0.2, max: 0.6, step: 0.01, value: state.me.match_default });
    const strictValue = h("b", { text: state.me.match_default.toFixed(2) });
    strict.addEventListener("input", () => { strictValue.textContent = Number(strict.value).toFixed(2); });
    let truth = null;
    async function loadTruth() {
      const d = await api.get("/api/t/class-list", { section });
      clear(truthBox);
      if (!d.students.length) return truthBox.append(note("info", `No students in ${section} yet.`));
      truth = table({ rows: d.students, select: { key: "roll", label: "Really in the photo" }, search: true,
        columns: [{ key: "roll", label: "Roll" }, { key: "name", label: "Name" }] });
      truthBox.append(truth.el);
    }
    const run = h("button", { class: "btn primary big", text: "🎯 Run the test", onclick: () => withButton(run, async () => {
      if (!photo.files().length || !truth || !truth.chosen.size) throw new Error("Add a test photo and tick who is really in it.");
      const form = new FormData();
      form.append("section", section); form.append("present", JSON.stringify([...truth.chosen]));
      form.append("threshold", strict.value); form.append("thorough", thorough.box.checked); form.append("anti_spoofing", spoof.box.checked);
      form.append("photos", photo.files()[0]);
      const close = busy("Scanning the photo…");
      let r; try { r = await api.form("/api/t/accuracy", form); } finally { close(); }
      const who = (list) => list.map((x) => `${x.roll} ${x.name}`).join(", ");
      clear(result).append(panel("Result of this photo",
        cards([["✅ Correct", `${r.correct.length} / ${r.present}`, "good"], ["🎯 Found", `${Math.round((100 * r.correct.length) / r.present)}%`, "coral"],
          ["🔍 Missed", r.missed.length, "peach"], ["❌ Wrongly marked", r.wrong.length, r.wrong.length ? "bad" : "mauve"], ["⏱️ Time", `${Math.round(r.seconds)} s`, "rust"]]),
        r.missed.length ? note("warn", `Missed (would have to be ticked by hand): ${who(r.missed)}`) : null,
        r.wrong.length ? note("bad", `Marked present but NOT in the photo: ${who(r.wrong)}`) : null,
        r.flagged.length ? note("info", `Missed because the proxy check thought these faces were a photo or screen: ${who(r.flagged)}. Try again with the proxy check off to test recognition alone.`) : null,
        h("img", { class: "result-photo", src: r.picture, alt: "Test photo with a box on every face" })));
      loadRuns();
    }) });
    async function loadRuns() {
      const d = await api.get("/api/t/accuracy");
      clear(runs);
      if (!d.rows.length) return runs.append(panel("All test runs", note("info", "No tests yet. Your first result will appear here.")));
      const present = d.rows.reduce((a, r) => a + r.really_present, 0), correct = d.rows.reduce((a, r) => a + r.correct, 0);
      const wrong = d.rows.reduce((a, r) => a + r.wrong, 0) / d.rows.length, secs = d.rows.reduce((a, r) => a + r.seconds, 0) / d.rows.length;
      runs.append(panel("All test runs",
        cards([["📷 Photos tested", d.rows.length, "mauve"], ["🎯 Students found", `${((100 * correct) / present).toFixed(1)}%`, "good"],
          ["❌ Wrong names per photo", wrong.toFixed(2), "bad"], ["⏱️ Average time", `${Math.round(secs)} s`, "rust"]]),
        h("p", { class: "muted", text: "Use these real numbers for the judges. For comparison, on the public LFW benchmark (1000 pairs) SnapRoll scored 90.9% at strictness 0.40." }),
        table({ rows: d.rows, columns: [{ key: "at", label: "When", render: (r) => (r.at || "").replace("T", " ").slice(0, 16) }, { key: "teacher", label: "Teacher" },
          { key: "section", label: "Section" }, { key: "faces", label: "Faces", num: true }, { key: "really_present", label: "Really present", num: true },
          { key: "correct", label: "Correct", num: true }, { key: "missed", label: "Missed", num: true }, { key: "wrong", label: "Wrong", num: true },
          { key: "threshold", label: "Strictness", num: true, render: (r) => Number(r.threshold).toFixed(2) }, { key: "seconds", label: "Seconds", num: true, render: (r) => Math.round(r.seconds) }] }).el));
    }
    box.append(panel(null, h("ol", {}, h("li", { text: "Take a class photo that was not used for registration." }), h("li", { text: "Tick who is really in it." }),
      h("li", { text: "SnapRoll scans it and compares its answer with yours." })),
      h("div", { class: "form-grid" }, field("Section", select(c.sections, section, (v) => { section = state.pick.section = v; loadTruth(); })))),
    h("div", { class: "cols-2" }, panel("Test photo", photo.el,
      h("details", { class: "more" }, h("summary", { text: "Settings" }), thorough.el, spoof.el, field(h("span", {}, "Match strictness: ", strictValue), strict))),
    panel("Who is really in it?", truthBox)),
    h("div", { class: "btn-row" }, run), result, runs);
    loadTruth(); loadRuns();
  }

  async function pageBackup(box) {
    clear(box);
    const file = h("input", { type: "file", accept: ".db" });
    const check = h("div");
    file.addEventListener("change", () => withButton(h("button"), async () => {
      clear(check);
      if (!file.files.length) return;
      const form = new FormData(); form.append("backup", file.files[0]);
      const info = await api.form("/api/t/restore", form);
      const sure = checkbox("Yes, replace all current data with this backup", false, (on) => { restore.disabled = !on; });
      const restore = h("button", { class: "btn danger", text: "♻️ Restore", disabled: true, onclick: () => withButton(restore, async () => {
        const again = new FormData(); again.append("backup", file.files[0]); again.append("confirm", "true");
        done(await api.form("/api/t/restore", again)); await moveTo(location.hash);
      }) });
      check.append(note("info", `This backup has ${info.students} student(s) and ${info.teachers} allowed teacher(s). If you are not on its allowed list, you will be signed out.`),
        sure.el, h("div", { class: "btn-row" }, restore));
    }));
    box.append(note("warn", "A backup holds face data, attendance and login hashes. Keep it private, e.g. on a pen drive, and never upload it anywhere public."),
      h("div", { class: "cols-2" },
        panel("Make a backup", h("p", { text: "Downloads a copy of all the data as one file." }),
          h("div", { class: "btn-row" }, h("a", { class: "btn primary", href: "/api/t/backup", download: "", text: "⬇️ Download backup" }))),
        panel("Restore a backup", h("p", {}, "This ", h("b", { text: "replaces all current data" }), " with the backup. A copy of the current data is saved first in the backups folder, just in case."),
          field("Backup file (.db)", file), check)));
  }

  async function pageTeacherAccount(box) {
    const d = await api.get("/api/t/account");
    clear(box);
    const current = h("input", { type: "password", inputmode: "numeric", maxlength: d.pin_length, autocomplete: "off" });
    const next = h("input", { type: "password", inputmode: "numeric", maxlength: d.pin_length, autocomplete: "off" });
    const repeat = h("input", { type: "password", inputmode: "numeric", maxlength: d.pin_length, autocomplete: "off" });
    const change = h("button", { class: "btn primary", text: "Change PIN", onclick: () => withButton(change, async () => {
      done(await api.post("/api/t/pin", { current: current.value, new: next.value, repeat: repeat.value }));
      current.value = next.value = repeat.value = "";
    }) });
    box.append(h("div", { class: "cols-2" },
      panel("My details", h("p", {}, h("b", { text: "Name: " }), d.name || "—", h("br"), h("b", { text: "Teacher ID: " }), d.id, h("br"), h("b", { text: "Email: " }), d.email)),
      panel("My classes", d.classes.length ? table({ rows: d.classes, columns: [{ key: "section", label: "Section" }, { key: "subject", label: "Subject" }] }).el : note("warn", "No classes yet."),
        d.full ? h("p", { class: "muted", text: "⭐ You have full access: every section and subject, sections, backups." })
          : d.advisor.length ? h("p", { class: "muted", text: `🧑‍🏫 Class advisor of: ${d.advisor.join(", ")}. You can give OD and manage these students.` }) : null,
        h("p", { class: "muted", text: "Only the admin can change your classes (in PowerShell)." }))),
    panel("Change PIN", d.demo ? note("info", "The demo teacher has no PIN. Sign in normally to change yours.")
      : [h("div", { class: "form-grid" }, field("Current PIN", current), field("New PIN", next), field("Repeat the new PIN", repeat)),
        h("p", { class: "muted", text: `🔑 PIN rule: ${d.pin_rule}.` }), h("div", { class: "btn-row" }, change)]));
  }

  // ================================================================ OD requests
  const DAY_MS = 86400000;
  const longDate = (iso) => { const [y, m, d] = iso.split("-").map(Number); return `${d} ${["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"][m - 1]} ${y}`; };
  const daysBetween = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / DAY_MS) + 1;
  const sizeText = (n) => (n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);
  const REQUEST_PILL = { Pending: ["warn", "⏳ Waiting"], Approved: ["good", "✅ Approved"], Rejected: ["bad", "❌ Rejected"], Withdrawn: ["od", "↩️ Withdrawn"] };
  const requestPill = (status) => h("span", { class: `pill ${REQUEST_PILL[status][0]}`, text: REQUEST_PILL[status][1] });

  /* Same layout as build_letter() in server.py (the server makes the saved copy). */
  function letterText(st, f, proofNames) {
    const days = f.start && f.end ? daysBetween(f.start, f.end) : 1;
    const when = !f.start ? "on [date]" : days <= 1 || !f.end ? `on ${longDate(f.start)}` : `from ${longDate(f.start)} to ${longDate(f.end)} (${days} days)`;
    const or = (v, hint) => (v && v.trim() ? v.trim() : `[${hint}]`);
    const proofs = proofNames.length ? proofNames.map((n, i) => `  ${i + 1}. ${n}`).join("\n") : "  [attach your proofs]";
    return `From\n${st.name}\nRoll number: ${st.roll}\n${st.department}, Year ${st.year}, ${st.section}\n\n` +
      `To\nThe Class Advisor\n${st.section}, Department of ${st.department}\n\n` +
      `Date: ${longDate(today())}\n\nSubject: Request for On Duty (OD) ${when}\n\nRespected Sir/Madam,\n\n` +
      `I, ${st.name} (${st.roll}) of ${st.section}, kindly request On Duty ${when} to take part in ${or(f.event, "event")}, ` +
      `organised by ${or(f.organiser, "organiser")} at ${or(f.venue, "venue")}.\n\n${or(f.reason, "your reason")}\n\n` +
      `I have attached the following proof(s) for your reference:\n${proofs}\n\n` +
      `I request you to kindly grant me On Duty for the above date(s).\n\nThanking you,\n\nYours sincerely,\n${st.name}\n${st.roll}`;
  }
  const letterBox = (text) => h("div", { class: "letter", text });

  function proofLinks(proofs, base, days) {
    return h("div", { class: "proofs" }, proofs.map((p) => p.available
      ? h("a", { class: "proof", href: `${base}?id=${p.id}`, target: "_blank", rel: "noopener",
        text: `${p.mime === "application/pdf" ? "📄" : "🖼️"} ${p.filename} · ${sizeText(p.size)}${p.mime === "application/pdf" ? " (download)" : ""}` })
      : h("span", { class: "proof gone", text: `🗑️ ${p.filename} (deleted ${days} days after the decision)` })));
  }

  /* Pick up to `max` proof files (PDF, JPG, PNG). */
  function proofPicker(max, onchange) {
    let files = [];
    const list = h("div", { class: "proofs" });
    const input = h("input", { type: "file", accept: "application/pdf,image/jpeg,image/png,.pdf,.jpg,.jpeg,.png", multiple: true, hidden: true,
      onchange: () => { addFiles([...input.files]); input.value = ""; } });
    function addFiles(list_) {
      for (const f of list_) {
        if (!/\.(pdf|jpe?g|png)$/i.test(f.name)) { toast(`${f.name} is not a PDF, JPG or PNG file.`, "error"); continue; }
        if (f.size > 5 * 1048576) { toast(`${f.name} is bigger than 5 MB.`, "error"); continue; }
        if (files.length >= max) { toast(`At most ${max} proofs.`, "info"); break; }
        files.push(f);
      }
      draw();
    }
    function draw() {
      clear(list);
      files.forEach((f, i) => list.append(h("span", { class: "proof" }, `${/\.pdf$/i.test(f.name) ? "📄" : "🖼️"} ${f.name} · ${sizeText(f.size)} `,
        h("button", { class: "x", type: "button", "aria-label": `Remove ${f.name}`, text: "×", onclick: () => { files.splice(i, 1); draw(); } }))));
      onchange && onchange(files);
    }
    const drop = h("div", { class: "drop",
      ondragover: (e) => { e.preventDefault(); drop.classList.add("over"); }, ondragleave: () => drop.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); drop.classList.remove("over"); addFiles([...e.dataTransfer.files]); } },
      h("div", { class: "big-ico", text: "📎" }),
      h("p", {}, h("b", { text: `Proofs (1 to ${max})` }), h("br"), h("small", { class: "muted", text: "Certificate, invitation, selection list or permission letter. PDF, JPG or PNG, up to 5 MB each." })),
      h("div", { class: "btn-row" }, h("button", { class: "btn soft", type: "button", text: "📁 Choose files", onclick: () => input.click() })),
      input, list);
    return { el: drop, files: () => files, clear: () => { files = []; draw(); } };
  }

  async function pageOdRequest(box) {
    const d = await api.get("/api/s/od");
    clear(box);
    const st = d.student;
    const f = { event: "", organiser: "", venue: "", start: today(), end: today(), reason: "" };
    let proofNames = [];
    const preview = letterBox("");
    const update = () => { preview.textContent = letterText(st, f, proofNames); };
    const input = (key, attrs) => h("input", { type: "text", value: f[key], ...attrs, oninput: (e) => { f[key] = e.target.value; update(); } });
    const event = input("event", { placeholder: "Inter-college hackathon", maxlength: 120 });
    const organiser = input("organiser", { placeholder: "Anna University", maxlength: 120 });
    const venue = input("venue", { placeholder: "Chennai", maxlength: 120 });
    const start = h("input", { type: "date", value: f.start, onchange: (e) => { f.start = e.target.value; if (f.end < f.start) { f.end = f.start; end.value = f.end; } update(); } });
    const end = h("input", { type: "date", value: f.end, onchange: (e) => { f.end = e.target.value; update(); } });
    const reason = h("textarea", { rows: 4, maxlength: 1500, placeholder: "Explain why you need OD, e.g. I have been selected to represent our college in the final round…",
      oninput: (e) => { f.reason = e.target.value; update(); } });
    const proofs = proofPicker(d.max_proofs, (files) => { proofNames = files.map((x) => x.name); update(); });
    const send = h("button", { class: "btn primary big", text: "📨 Send request", onclick: () => withButton(send, async () => {
      const form = new FormData();
      for (const [k, v] of Object.entries(f)) form.append(k, v);
      proofs.files().forEach((x) => form.append("proofs", x, x.name));
      done(await api.form("/api/s/od", form));
      render();
    }) });
    update();
    box.append(h("div", { class: "cols-2" },
      panel("Your request",
        h("div", { class: "form-grid" }, field("Event / competition", event), field("Organised by", organiser)),
        h("div", { class: "form-grid" }, field("Venue", venue), field("From", start), field("To (included)", end)),
        field("Reason", reason, "at least 20 letters"),
        h("div", { class: "btn-row" }), proofs.el,
        h("div", { class: "btn-row" }, send),
        h("p", { class: "muted", text: `Your class advisor sees the letter and proofs. Proof files are deleted ${d.proof_days} days after the decision; the letter stays.` })),
      panel("📄 Letter preview", preview)));

    const mine = panel("My requests");
    if (!d.requests.length) mine.append(note("info", "No requests yet."));
    for (const r of d.requests) {
      const withdraw = r.status === "Pending" ? h("button", { class: "btn danger small", text: "Withdraw", onclick: (e) => withButton(e.target, async () => {
        done(await api.post("/api/s/od/withdraw", { id: r.id })); render(); }) }) : null;
      mine.append(h("article", { class: "request" },
        h("div", { class: "request-head" }, h("div", {}, h("b", { text: r.event }), h("br"),
          h("small", { class: "muted", text: `${fmtDate(r.start_date)}${r.days > 1 ? ` to ${fmtDate(r.end_date)} · ${r.days} days` : ""} · sent ${fmtDate(r.submitted_at)}` })), requestPill(r.status)),
        r.status === "Approved" ? note("good", `Approved by ${r.decided_by_name || "your advisor"}. These classes count as attended.${r.teacher_note ? ` Note: ${r.teacher_note}` : ""}`) : null,
        r.status === "Rejected" ? note("bad", `Rejected by ${r.decided_by_name || "your advisor"}: ${r.teacher_note}`) : null,
        proofLinks(r.proofs, "/api/s/od/proof", d.proof_days),
        h("details", { class: "more" }, h("summary", { text: "View letter" }), letterBox(r.letter)),
        withdraw ? h("div", { class: "btn-row" }, withdraw) : null));
    }
    box.append(mine);
  }

  function odRequestsPanel(req) {
    const wrap = panel(`📝 OD requests from students${req.pending.length ? ` (${req.pending.length} waiting)` : ""}`);
    if (!req.pending.length) wrap.append(note("info", "No requests waiting. Students send them from their Request OD page."));
    for (const r of req.pending) {
      const noteBox = h("input", { type: "text", maxlength: 300, placeholder: "Note to the student (needed when rejecting)" });
      const decide = (approve) => (e) => withButton(e.target, async () => {
        done(await api.post("/api/t/od-requests/decide", { id: r.id, approve, note: noteBox.value })); render();
      });
      wrap.append(h("article", { class: "request" },
        h("div", { class: "request-head" }, h("div", {}, h("b", { text: `${r.name} (${r.roll}) · ${r.section_now}` }), h("br"),
          h("span", { text: `${r.event} · ${r.organiser}, ${r.venue}` }), h("br"),
          h("small", { class: "muted", text: `${fmtDate(r.start_date)}${r.days > 1 ? ` to ${fmtDate(r.end_date)} · ${r.days} days` : ""} · sent ${(r.submitted_at || "").replace("T", " ").slice(0, 16)}` })),
        requestPill(r.status)),
        proofLinks(r.proofs, "/api/t/od-requests/proof", req.proof_days),
        h("details", { class: "more" }, h("summary", { text: "Read the letter" }), letterBox(r.letter)),
        field("Note", noteBox),
        h("div", { class: "btn-row" },
          h("button", { class: "btn primary", text: "✅ Approve and give OD", onclick: decide(true) }),
          h("button", { class: "btn danger", text: "❌ Reject", onclick: decide(false) }))));
    }
    if (req.decided.length) {
      wrap.append(h("details", { class: "more" }, h("summary", { text: `Decided recently (${req.decided.length})` }),
        table({ rows: req.decided, columns: [{ key: "roll", label: "Roll" }, { key: "name", label: "Name" }, { key: "event", label: "Event" },
          { key: "start_date", label: "Dates", render: (r) => `${fmtDate(r.start_date)}${r.days > 1 ? ` → ${fmtDate(r.end_date)}` : ""}` },
          { key: "status", label: "Decision", render: (r) => requestPill(r.status) }, { key: "decided_by_name", label: "By" },
          { key: "teacher_note", label: "Note" }] }).el));
    }
    return wrap;
  }

  // ================================================================ student pages
  async function pageMine(box) {
    const d = await api.get("/api/s/attendance");
    clear(box).append(h("h2", { text: `👋 Hi, ${state.me.name}` }), studentDetail(d));
  }

  async function pageSkip(box) {
    const d = await api.get("/api/s/skip");
    clear(box);
    if (d.empty) return box.append(note("info", "No attendance saved for you yet, so there is nothing to plan."));
    const limit = LOW();
    const spare = (att, cls) => Math.floor((100 * att - limit * cls) / limit);
    box.append(panel("Your subjects", table({ rows: d.subjects, columns: [
      { key: "subject", label: "Subject" }, { key: "percentage", label: "Attendance %", render: (r) => pctBar(r.percentage) },
      { key: "safe", label: "Skip the next class?", render: (r) => (spare(r.attended, r.classes) >= 1 ? h("span", { class: "pill good", text: "✅ Safe" }) : h("span", { class: "pill bad", text: "❌ No" })) },
      { key: "advice", label: "What to do", render: (r) => (spare(r.attended, r.classes) === 0 ? "Don't miss the next one" : r.advice) },
      { key: "next", label: "Next class" }] }).el));

    let subject = d.subjects[0].subject;
    const skipValue = h("b", { text: "1" }), thenValue = h("b", { text: "0" });
    const skip = h("input", { type: "range", min: 0, max: 10, step: 1, value: 1 });
    const then = h("input", { type: "range", min: 0, max: 20, step: 1, value: 0 });
    const out = h("div");
    const draw = () => {
      const sub = d.subjects.find((x) => x.subject === subject);
      const k = Number(skip.value), t = Number(then.value);
      skipValue.textContent = k; thenValue.textContent = t;
      const nowPct = (100 * sub.attended) / sub.classes;
      const att = sub.attended + t, cls = sub.classes + k + t;
      const after = (100 * att) / cls;
      const overall = (100 * (d.attended + t)) / (d.classes + k + t);
      const safe = 100 * att >= limit * cls;
      const left = spare(att, cls);
      const need = Math.ceil((limit * cls - 100 * att) / (100 - limit));
      clear(out).append(
        cards([[`📊 ${subject} now`, `${nowPct.toFixed(1)}%`, "mauve"], ["🔮 After your plan", `${after.toFixed(1)}%`, safe ? "good" : "bad"],
          ["📈 Change", `${after - nowPct >= 0 ? "+" : ""}${(after - nowPct).toFixed(1)}%`, "peach"],
          ["🎓 Overall after", `${overall.toFixed(1)}%`, overall >= limit ? "good" : "bad"]]),
        safe ? note("good", `Safe! ${subject} stays at or above ${limit}%. ${left ? `After that you can still miss ${left} more.` : "But after that you cannot miss any more."}`)
          : note("bad", `${subject} drops below ${limit}%. Then you must attend the next ${need} classes in a row to get back.`),
        sub.next ? h("p", { class: "muted", text: `⏰ Your next ${subject} class: ${sub.next}.` }) : null);
    };
    skip.addEventListener("input", draw); then.addEventListener("input", draw);
    box.append(panel("🧮 Plan it",
      h("div", { class: "form-grid" },
        field("Subject", select(d.subjects.map((x) => x.subject), subject, (v) => { subject = v; draw(); })),
        field(h("span", {}, "Classes I will miss: ", skipValue), skip),
        field(h("span", {}, "Then classes I will attend: ", thenValue), then)),
      out, h("p", { class: "muted", text: "🏅 OD counts as attended. This is only a plan: your teacher still marks the real attendance." })));
    draw();
  }

  async function pageUpcoming(box) {
    const d = await api.get("/api/s/upcoming");
    clear(box);
    if (!d.rows.length) return box.append(note("info", "No upcoming classes. Your teacher has not added the timetable yet."));
    const first = d.rows[0];
    box.append(cards([["⏰ Next class", first.subject, "coral"], ["🕘 When", `${first.when}, ${first.start}`, "mauve"], ["📚 Next 7 days", `${d.rows.length} classes`, "rust"]]));
    if (d.rows.some((r) => r.od)) box.append(note("info", "🏅 You are on OD for some of these classes. They still count as attended."));
    box.append(panel(null, table({ rows: d.rows, columns: [{ key: "when", label: "When" }, { key: "start", label: "Time", render: (r) => `${r.start} - ${r.end}` },
      { key: "subject", label: "Subject" }, { key: "room", label: "Room" }, { key: "od", label: "OD", render: (r) => (r.od ? h("span", { class: "pill od", text: `🏅 ${r.od}` }) : "") }] }).el));
  }

  async function pageStudentAccount(box) {
    const d = await api.get("/api/s/account");
    clear(box);
    const current = h("input", { type: "password", autocomplete: "current-password" });
    const next = h("input", { type: "password", autocomplete: "new-password" });
    const repeat = h("input", { type: "password", autocomplete: "new-password" });
    const change = h("button", { class: "btn primary", text: "Change password", onclick: () => withButton(change, async () => {
      done(await api.post("/api/s/password", { current: current.value, new: next.value, repeat: repeat.value }));
      current.value = next.value = repeat.value = "";
    }) });
    box.append(h("div", { class: "cols-2" },
      panel("My details", h("p", {}, h("b", { text: "Name: " }), d.name, h("br"), h("b", { text: "Roll number: " }), d.roll, h("br"),
        h("b", { text: "Section: " }), d.section, h("br"), h("b", { text: "Email: " }), d.email, h("br"),
        h("b", { text: "Department: " }), `${d.department}, year ${d.year}`), h("p", { class: "muted", text: "Wrong details? Ask your teacher." })),
      panel("Change password", h("div", { class: "form-grid" }, field("Current password", current)),
        h("div", { class: "form-grid" }, field("New password", next), field("Repeat the new password", repeat)),
        h("p", { class: "muted", text: `🔑 Password rule: ${d.password_rule}.` }), h("div", { class: "btn-row" }, change))));
  }

  boot();
})();
