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
      target.innerHTML = d.html || "";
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
