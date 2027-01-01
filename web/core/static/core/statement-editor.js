/* Toolbar and live preview for Markdown statements. Used by the admin's
   statement page and by the teacher's task editor. */
(function () {
  var PREVIEW_URL = document.querySelector("[data-preview-url]").dataset.previewUrl;
  var csrf = document.querySelector("[name=csrfmiddlewaretoken]").value;

  // --- toolbar insertions -------------------------------------------------
  function surround(ta, before, after, placeholder) {
    var s = ta.selectionStart, e = ta.selectionEnd;
    var sel = ta.value.slice(s, e) || placeholder || "";
    var out = ta.value.slice(0, s) + before + sel + after + ta.value.slice(e);
    ta.value = out;
    ta.focus();
    ta.selectionStart = s + before.length;
    ta.selectionEnd = s + before.length + sel.length;
  }
  function linePrefix(ta, prefix) {
    var s = ta.selectionStart;
    var lineStart = ta.value.lastIndexOf("\n", s - 1) + 1;
    ta.value = ta.value.slice(0, lineStart) + prefix + ta.value.slice(lineStart);
    ta.focus();
    ta.selectionStart = ta.selectionEnd = s + prefix.length;
  }
  var ACTIONS = {
    bold:  function (ta) { surround(ta, "**", "**", "bold"); },
    italic:function (ta) { surround(ta, "*", "*", "italic"); },
    code:  function (ta) { surround(ta, "`", "`", "code"); },
    h2:    function (ta) { linePrefix(ta, "## "); },
    ul:    function (ta) { linePrefix(ta, "- "); },
    ol:    function (ta) { linePrefix(ta, "1. "); },
    quote: function (ta) { linePrefix(ta, "> "); },
    link:  function (ta) { surround(ta, "[", "](https://)", "text"); },
    pre:   function (ta) { surround(ta, "\n```\n", "\n```\n", "code"); },
    imath: function (ta) { surround(ta, "$", "$", "x"); },
    dmath: function (ta) { surround(ta, "\n$$\n", "\n$$\n", "\\sum_{i=1}^{n} a_i"); },
    table: function (ta) {
      surround(ta, "", "", "");
      var s = ta.selectionStart, before = ta.value.slice(0, s), after = ta.value.slice(s);
      // A table needs an empty line above it, and takes the next line as one
      // of its rows unless there is an empty line below it too.
      var t = (!before || /\n\n$/.test(before) ? "" : /\n$/.test(before) ? "\n" : "\n\n")
        + "| A | B |\n|---|---|\n| 1 | 2 |\n"
        + (/^(\n|$)/.test(after) ? "" : "\n");
      ta.value = before + t + after;
      ta.focus(); ta.selectionStart = ta.selectionEnd = s + t.length;
    }
  };

  document.querySelectorAll(".md-toolbar").forEach(function (bar) {
    var taId = bar.getAttribute("data-for");
    var ta = document.getElementById(taId);
    bar.querySelectorAll("button[data-md]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        (ACTIONS[btn.getAttribute("data-md")] || function () {})(ta);
      });
    });

    // --- write / preview tabs --------------------------------------------
    var preview = bar.parentNode.querySelector(".md-preview");
    var fmtSel = bar.closest(".stmt-card").querySelector("[name^=format_]");
    bar.querySelectorAll(".md-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        bar.querySelectorAll(".md-tab").forEach(function (t) { t.classList.remove("active"); });
        tab.classList.add("active");
        var showPreview = tab.getAttribute("data-tab") === "preview";
        ta.classList.toggle("hidden", showPreview);
        preview.classList.toggle("active", showPreview);
        if (showPreview) renderPreview(ta, preview, fmtSel);
      });
    });
  });

  // --- pictures -----------------------------------------------------------
  // A chosen picture waits in a hidden file input and is sent with the form;
  // the text only names it. Until then the preview shows it from memory.
  var fresh = {}, store = document.getElementById("picture-files");
  var box = document.getElementById("picture-box");

  function freeName(original, ext) {
    var base = original.replace(/\.[^.]*$/, "").normalize("NFD").toLowerCase()
      .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40).replace(/-+$/, "") || "picture";
    var taken = box.dataset.names.split(" ").concat(Object.keys(fresh)), name = base + "." + ext, n = 2;
    while (taken.indexOf(name) >= 0) name = base + "-" + (n++) + "." + ext;
    return name;
  }
  // A phone photo is far larger than a page needs, and than the site accepts.
  function shrink(file) {
    if (file.size <= 700 * 1024 || file.type === "image/gif") return Promise.resolve(file);
    return createImageBitmap(file).then(function (bmp) {
      var k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
      var canvas = document.createElement("canvas");
      canvas.width = Math.round(bmp.width * k); canvas.height = Math.round(bmp.height * k);
      var ctx = canvas.getContext("2d");
      ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height);
      return new Promise(function (done) { canvas.toBlob(done, "image/jpeg", 0.88); });
    }).then(function (blob) { return blob && blob.size < file.size ? blob : file; });
  }
  function sendAll() {
    var list = new DataTransfer();
    Object.keys(fresh).forEach(function (name) { list.items.add(fresh[name].file); });
    store.files = list.files;
  }
  function addPicture(file, ta) {
    var ext = { "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp" };
    if (!ext[file.type]) { alert(box.dataset.bad); return Promise.resolve(); }
    return shrink(file).then(function (blob) {
      var name = freeName(file.name, ext[blob.type]);
      fresh[name] = { file: new File([blob], name, { type: blob.type }), url: URL.createObjectURL(blob) };
      sendAll();
      var s = ta.selectionStart, before = ta.value.slice(0, s), after = ta.value.slice(s);
      var text = (!before || /\n\n$/.test(before) ? "" : /\n$/.test(before) ? "\n" : "\n\n")
        + "![](" + name + ")\n" + (/^(\n|$)/.test(after) ? "" : "\n");
      ta.value = before + text + after;
      ta.selectionStart = ta.selectionEnd = s + text.length;
      var fig = document.createElement("figure"), img = document.createElement("img");
      var label = document.createElement("div");
      img.src = fresh[name].url; img.alt = ""; label.className = "mono"; label.textContent = name;
      fig.append(img, label);
      box.querySelector(".pics").appendChild(fig);
      box.hidden = false;
      var tab = ta.closest(".stmt-card").querySelector(".md-tab.active");
      if (tab && tab.dataset.tab === "preview") tab.click();
    }).catch(function () { alert(box.dataset.bad); });
  }
  if (store && box) {
    document.querySelectorAll("[data-picture]").forEach(function (btn) {
      var ta = document.getElementById(btn.closest(".md-toolbar").getAttribute("data-for"));
      var picker = document.createElement("input");
      picker.type = "file"; picker.multiple = true;
      picker.accept = "image/png,image/jpeg,image/gif,image/webp";
      btn.addEventListener("click", function () { picker.click(); });
      picker.addEventListener("change", function () {
        var files = Array.from(picker.files);
        picker.value = "";
        files.reduce(function (p, f) { return p.then(function () { return addPicture(f, ta); }); },
                     Promise.resolve());
      });
    });
  }

  function renderPreview(ta, target, fmtSel) {
    target.innerHTML = "…";
    var params = new URLSearchParams();
    params.set("body", ta.value);
    params.set("format", fmtSel ? fmtSel.value : "md");
    fetch(PREVIEW_URL, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded", "X-CSRFToken": csrf },
      body: params.toString()
    })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      var page = document.createElement("template");
      page.innerHTML = d.html || "";
      page.content.querySelectorAll("img").forEach(function (img) {
        var name = (img.getAttribute("src") || "").split("/").pop();
        if (Object.prototype.hasOwnProperty.call(fresh, name)) img.src = fresh[name].url;
      });
      target.replaceChildren(page.content);
      if (window.renderMathInElement) {
        renderMathInElement(target, {
          delimiters: [
            { left: "$$", right: "$$", display: true },
            { left: "$", right: "$", display: false }
          ],
          throwOnError: false,
          ignoredTags: ["script", "noscript", "style", "textarea", "pre", "code"]
        });
      }
    })
    .catch(function () { target.innerHTML = "<em style='color:#c0392b'>✕</em>"; });
  }
})();
