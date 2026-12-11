(function () {
  // Create / Edit Split Rule: show the wallet or the beneficiary dropdown for the chosen Destination Type,
  // and the right example in the value box for Fix Amount or Percentage. The server checks everything again.
  var form = document.querySelector("[data-rule-form]");
  if (!form) return;

  function syncDestination() {
    var chosen = form.querySelector("[data-destination-type]:checked");
    form.querySelectorAll("[data-destination]").forEach(function (block) {
      block.hidden = !chosen || block.dataset.destination !== chosen.value;
    });
  }

  function syncPlaceholder() {
    var method = form.querySelector("[data-amount-type]:checked");
    var input = form.querySelector("[data-value-input]");
    if (method && input) input.placeholder = method.value === "percentage" ? "e.g 15%" : "e.g ₦30,000";
  }

  form.querySelectorAll("[data-destination-type]").forEach(function (radio) { radio.addEventListener("change", syncDestination); });
  form.querySelectorAll("[data-amount-type]").forEach(function (radio) { radio.addEventListener("change", syncPlaceholder); });
  syncDestination();
  syncPlaceholder();
})();
