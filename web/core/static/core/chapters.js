/* Two dropdowns, class and chapter: the second lists only the chapters of the
   class chosen in the first. Without JavaScript it lists them all, in groups. */
(function () {
  function connect(box) {
    var grade = box.querySelector("[name=grade]"), chapter = box.querySelector("[name=chapter]");
    var groups = [].slice.call(chapter.querySelectorAll("optgroup"));
    function show() {
      var chosen = chapter.value, found = false;
      groups.forEach(function (g) { if (g.parentNode) g.remove(); });
      while (chapter.options.length > 1) chapter.remove(1);
      groups.forEach(function (g) {
        if (g.dataset.grade !== grade.value) return;
        [].forEach.call(g.children, function (o) {
          var copy = new Option(o.textContent, o.value);
          if (o.value === chosen) found = true;
          chapter.add(copy);
        });
      });
      chapter.value = found ? chosen : "";
      chapter.hidden = chapter.options.length < 2;
    }
    grade.addEventListener("change", show);
    show();
  }
  document.querySelectorAll("[data-place]").forEach(connect);
  var add = document.getElementById("add-place");
  if (!add) return;
  add.hidden = false;
  add.addEventListener("click", function () {
    var row = document.getElementById("tpl-place").content.cloneNode(true).firstElementChild;
    add.parentNode.insertBefore(row, add);
    connect(row);
    row.querySelector("select").focus();
  });
})();
