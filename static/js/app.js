/* Progressive enhancement only.
 *
 * Every control works without this file. <details> opens and closes natively,
 * the checkboxes submit with the form, and the chips are already rendered by
 * the server. All this adds is keeping the chips in step while boxes are being
 * ticked, and making a chip's × remove that selection.
 *
 * Deliberately defensive throughout: anything missing just means the page
 * behaves as it does with scripting off, rather than throwing. */
(function () {
  "use strict";

  function wire(root) {
    var tags = root.querySelector("[data-ms-tags]");
    var placeholder = root.querySelector("[data-ms-placeholder]");
    var boxes = Array.prototype.slice.call(
      root.querySelectorAll('.ms-options input[type="checkbox"]')
    );
    if (!tags || boxes.length === 0) return;

    function labelOf(box) {
      var span = box.parentElement && box.parentElement.querySelector("span");
      return span ? span.textContent.trim() : box.value;
    }

    /** Rebuilds the chips to match the boxes. */
    function refresh() {
      Array.prototype.slice
        .call(tags.querySelectorAll(".ms-tag"))
        .forEach(function (tag) { tag.remove(); });

      var chosen = boxes.filter(function (b) { return b.checked; });

      chosen.forEach(function (box) {
        var tag = document.createElement("span");
        tag.className = "ms-tag";
        tag.setAttribute("data-ms-tag", box.value);
        tag.appendChild(document.createTextNode(labelOf(box)));

        var remove = document.createElement("button");
        remove.type = "button";
        remove.className = "ms-tag-x";
        remove.setAttribute("aria-label", "Remove " + labelOf(box));
        remove.setAttribute("tabindex", "-1");
        remove.textContent = "×";
        remove.addEventListener("click", function (event) {
          // The chips sit inside <summary>, so a click would otherwise toggle
          // the panel open or shut as a side effect of removing a tag.
          event.preventDefault();
          event.stopPropagation();
          box.checked = false;
          refresh();
        });

        tag.appendChild(remove);
        tags.insertBefore(tag, placeholder || null);
      });

      if (placeholder) placeholder.hidden = chosen.length > 0;
    }

    boxes.forEach(function (box) {
      box.addEventListener("change", refresh);
    });

    var all = root.querySelector("[data-multi-all]");
    var none = root.querySelector("[data-multi-none]");
    function setAll(state) {
      boxes.forEach(function (box) { box.checked = state; });
      refresh();
    }
    if (all) all.addEventListener("click", function () { setAll(true); });
    if (none) none.addEventListener("click", function () { setAll(false); });

    // Server-rendered chips already include the × markup; rebuilding once on
    // load wires those buttons up without duplicating the markup here.
    refresh();
  }

  function init() {
    Array.prototype.slice
      .call(document.querySelectorAll("[data-multi]"))
      .forEach(wire);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
