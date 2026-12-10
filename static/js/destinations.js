(function () {
  // Create Wallet: "No Targeted Amount" empties and disables the target box
  var noTarget = document.querySelector("[data-no-target]");
  var target = document.querySelector("[data-target-input]");
  function syncTarget() {
    if (!noTarget || !target) return;
    target.disabled = noTarget.checked;
    if (noTarget.checked) target.value = "";
  }
  if (noTarget) {
    noTarget.addEventListener("change", syncTarget);
    syncTarget();
  }

  // Accent colour: the dot in the select shows the chosen colour
  var colorSelect = document.querySelector("[data-color-select]");
  var swatch = document.querySelector("[data-swatch]");
  function syncSwatch() {
    if (colorSelect && swatch) swatch.dataset.color = colorSelect.value;
  }
  if (colorSelect) {
    colorSelect.addEventListener("change", syncSwatch);
    syncSwatch();
  }

  // Escape closes a modal by following its close link
  document.addEventListener("keydown", function (event) {
    var close = document.querySelector(".sheet__close");
    if (event.key === "Escape" && close) window.location.href = close.href;
  });
})();
