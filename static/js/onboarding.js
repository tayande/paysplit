(function () {
  // Profile Basics: the dialling code beside the phone box follows the chosen country
  var select = document.querySelector("[data-country-select]");
  var code = document.querySelector("[data-dial-code]");
  if (select && code) {
    select.addEventListener("change", function () {
      code.textContent = select.options[select.selectedIndex].dataset.dial;
    });
  }
})();
