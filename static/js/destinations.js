(function () {
  // Create / Edit Wallet: "No Targeted Amount" empties and disables the target box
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

  // Add beneficiary: once a bank is chosen and 10 digits typed, ask the server for the account name.
  // This is only a preview; the server checks the account again when the form is saved.
  var bankSelect = document.querySelector("[data-bank-select]");
  var numberInput = document.querySelector("[data-account-number]");
  var lookupLine = document.querySelector("[data-lookup]");
  var nameInput = document.querySelector("[data-beneficiary-name]");
  var tick = document.querySelector("template[data-tick]");
  var lastChecked = "";
  var autoFilledName = "";

  function showLookup(text, ok) {
    lookupLine.hidden = false;
    lookupLine.className = "lookup " + (ok ? "lookup--ok" : "lookup--error");
    lookupLine.textContent = text;
    if (ok && tick) lookupLine.appendChild(tick.content.cloneNode(true));
  }

  function checkAccount() {
    numberInput.value = numberInput.value.replace(/\D/g, "").slice(0, 10);
    var key = bankSelect.value + ":" + numberInput.value;
    if (!bankSelect.value || numberInput.value.length !== 10) {
      lookupLine.hidden = true;
      lastChecked = "";
      return;
    }
    if (key === lastChecked) return;
    lastChecked = key;
    showLookup("Checking account…", true);
    var form = numberInput.closest("form");
    var url = form.dataset.lookupUrl + "?bank_code=" + encodeURIComponent(bankSelect.value) +
      "&account_number=" + encodeURIComponent(numberInput.value);
    fetch(url, { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin" })
      .then(function (response) { return response.json(); })
      .then(function (data) {
        if (key !== lastChecked) return; // the user changed the number meanwhile
        if (data.ok) {
          showLookup(data.account_name, true);
          // Fill the name box, unless the user has typed their own name there
          if (nameInput && (!nameInput.value || nameInput.value === autoFilledName)) {
            autoFilledName = data.account_name.replace(/\w\S*/g, function (word) {
              return word.charAt(0).toUpperCase() + word.slice(1).toLowerCase();
            });
            nameInput.value = autoFilledName;
          }
        } else {
          showLookup(data.error, false);
        }
      })
      .catch(function () {
        if (key === lastChecked) showLookup("We could not check this account right now.", false);
      });
  }

  if (bankSelect && numberInput && lookupLine) {
    numberInput.addEventListener("input", checkAccount);
    bankSelect.addEventListener("change", checkAccount);
    checkAccount();
  }

  // Beneficiary detail: show / hide the full account number, and copy it
  var accountDisplay = document.querySelector("[data-account-display]");
  var accountToggle = document.querySelector("[data-account-toggle]");
  if (accountDisplay && accountToggle) {
    accountToggle.addEventListener("click", function () {
      var showing = accountToggle.getAttribute("aria-pressed") === "true";
      accountDisplay.textContent = showing ? accountDisplay.dataset.masked : accountDisplay.dataset.full;
      accountToggle.setAttribute("aria-pressed", String(!showing));
      accountToggle.setAttribute("aria-label", showing ? "Show account number" : "Hide account number");
    });
  }
  var copyButton = document.querySelector("[data-copy]");
  var copied = document.querySelector("[data-copied]");
  if (copyButton && navigator.clipboard) {
    copyButton.addEventListener("click", function () {
      navigator.clipboard.writeText(copyButton.dataset.copy).then(function () {
        if (copied) copied.textContent = "Account number copied.";
      });
    });
  }

  // Escape closes a modal by following its close link
  document.addEventListener("keydown", function (event) {
    var close = document.querySelector(".sheet__close");
    if (event.key === "Escape" && close) window.location.href = close.href;
  });
})();
